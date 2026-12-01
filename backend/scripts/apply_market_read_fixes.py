"""Inspect or apply the two market-read fixes using a separate operator DSN.

No credentials are printed and backend/.env is never changed. The index is
built concurrently on an existing database; GRANTs/policies are transactional.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time
import asyncpg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from src.core.config import get_settings
from src.market_data.db_news import _SQL, recent_db_news
from src.market_data.analysis_queries import get_price_analysis


async def run(args):
    settings=get_settings()
    operator_dsn=dotenv_values(args.operator_env).get('DATABASE_URL')
    if not operator_dsn: raise ValueError('OPERATOR_DATABASE_URL_REQUIRED')
    reader=await asyncpg.connect(settings.database_url,timeout=8,command_timeout=8,statement_cache_size=0)
    operator=None
    result={'applied':False}
    try:
        operator=await asyncpg.connect(operator_dsn,timeout=8,command_timeout=90,statement_cache_size=0)
        identity='SELECT current_database(),inet_server_addr()::text,inet_server_port()'
        if tuple(await reader.fetchrow(identity)) != tuple(await operator.fetchrow(identity)):
            raise ValueError('OPERATOR_AND_RUNTIME_DATABASE_MISMATCH')
        result['runtime_role']=await reader.fetchval('SELECT current_user')
        if not await reader.fetchval("SELECT pg_has_role(current_user,'finmind_app_runtime','MEMBER')"):
            raise ValueError('RUNTIME_ROLE_MUST_INHERIT_FINMIND_APP_RUNTIME')
        result['before']={
            'activity_select':await reader.fetchval("SELECT has_table_privilege(current_user,'public.daily_market_activity','SELECT')"),
            'index_present':await reader.fetchval("SELECT to_regclass('public.idx_text_chunks_document_current') IS NOT NULL"),
        }
        if args.apply:
            # No long writer-blocking CREATE INDEX on the shared database.
            await operator.execute("SET lock_timeout='2s'")
            sql=(ROOT/'PostgreSQL/migrations/20261127000100_news_document_lookup.sql').read_text(encoding='utf-8')
            await operator.execute(sql.replace('CREATE INDEX IF NOT EXISTS','CREATE INDEX CONCURRENTLY IF NOT EXISTS'))
            if not await operator.fetchval("SELECT indisvalid FROM pg_index WHERE indexrelid='public.idx_text_chunks_document_current'::regclass"):
                raise ValueError('NEWS_INDEX_INVALID_REQUIRES_OPERATOR_REVIEW')
            async with operator.transaction():
                await operator.execute((ROOT/'PostgreSQL/migrations/20261127000200_market_reader_access.sql').read_text(encoding='utf-8'))
            result['applied']=True
        if args.apply or result['before']['index_present']:
            pool=await asyncpg.create_pool(settings.database_url,min_size=1,max_size=1,timeout=8,
                command_timeout=8,statement_cache_size=0,
                server_settings={'default_transaction_read_only':'on'})
            try:
                started=time.monotonic()
                articles=await recent_db_news(pool,10)
                result['news']={'seconds':round(time.monotonic()-started,3),'articles':len(articles),
                    'latest':max((a['published_at'] or '' for a in articles),default=None)}
                result['news_plan']=json.loads(await reader.fetchval('EXPLAIN (FORMAT JSON) '+_SQL,10))
                started=time.monotonic()
                try:
                    analysis=await get_price_analysis(pool,'FPT')
                    result['analysis']={'seconds':round(time.monotonic()-started,3),'status':analysis.get('status'),
                        'as_of':analysis.get('as_of')}
                except Exception as exc:
                    result['analysis']={'error_type':type(exc).__name__}
            finally:
                await pool.close()
        result['after']={
            'activity_select':await reader.fetchval("SELECT has_table_privilege(current_user,'public.daily_market_activity','SELECT')"),
            'activity_insert':await reader.fetchval("SELECT has_table_privilege(current_user,'public.daily_market_activity','INSERT')"),
            'source_name_select':await reader.fetchval("SELECT has_column_privilege(current_user,'public.sources','name','SELECT')"),
        }
        return result
    finally:
        await reader.close(timeout=3)
        if operator: await operator.close(timeout=3)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--operator-env',type=Path,default=ROOT/'backend/.env.operator')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    try:
        result=asyncio.run(run(args))
    except Exception as exc:
        # Never echo a driver exception or DSN.
        print(json.dumps({'error_type':type(exc).__name__,'message':'Market-read fix did not finish; inspect database state before retrying.'}))
        return 1
    encoded=json.dumps(result,indent=2,default=str)
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(encoded+'\n',encoding='utf-8')
    print(encoded)
    return 0


if __name__=='__main__': raise SystemExit(main())
