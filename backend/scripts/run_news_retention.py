"""Run rolling seven-day News retention, optionally verifying with a rollback."""
import argparse
import asyncio
import importlib.util
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys

BACKEND=Path(__file__).resolve().parents[1]
if (BACKEND/'src').exists():sys.path.insert(0,str(BACKEND))


class VerifiedRollback(Exception):
    pass


async def execute(args):
    from src.core.config import get_settings
    from src.documents.admin_ingestion import Queue
    from src.documents.admin_news_index import connect_writer
    try:
        from src.documents.news_retention import run
    except ImportError:
        spec=importlib.util.spec_from_file_location('src.documents.news_retention','/state/news_retention_lib.py')
        module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
        run=module.run
    settings=get_settings();queue=Queue(settings.admin_ingestion_directory)
    conn=await connect_writer(settings)
    report={}
    try:
        # Serialize with Queue.due/create_job for the entire corpus switch and purge.
        with queue.connect() as control:
            if getattr(queue,'postgres',False):
                control.execute('LOCK TABLE jobs IN SHARE ROW EXCLUSIVE MODE')
            if control.execute("SELECT 1 FROM jobs WHERE status IN ('QUEUED','RUNNING')").fetchone():
                return dict(skipped='NEWS_JOB_IS_RUNNING')
            try:
                async with conn.transaction():
                    before=await conn.fetchrow('''SELECT
                        (SELECT count(*) FROM public.observations) observations,
                        (SELECT count(*) FROM public.price_bars) prices,
                        (SELECT count(*) FROM public.documents WHERE doc_type<>'NEWS') other_documents,
                        (SELECT count(*) FROM public.text_chunks t JOIN public.documents d USING(document_id)
                         WHERE d.doc_type<>'NEWS') other_chunks,
                        (SELECT count(*) FROM research_chat.messages) messages''')
                    report=await run(conn,settings,apply=args.apply or args.verify_rollback)
                    after=await conn.fetchrow('''SELECT
                        (SELECT count(*) FROM public.observations) observations,
                        (SELECT count(*) FROM public.price_bars) prices,
                        (SELECT count(*) FROM public.documents WHERE doc_type<>'NEWS') other_documents,
                        (SELECT count(*) FROM public.text_chunks t JOIN public.documents d USING(document_id)
                         WHERE d.doc_type<>'NEWS') other_chunks,
                        (SELECT count(*) FROM research_chat.messages) messages''')
                    for key in ('observations','prices','other_documents','messages'):
                        if before[key]!=after[key]:raise ValueError('NON_NEWS_DATA_CHANGED:'+key)
                    if after['other_chunks']<before['other_chunks']:raise ValueError('NON_NEWS_CHUNKS_REMOVED')
                    report['protected_counts_verified']=True
                    if args.verify_rollback:raise VerifiedRollback()
            except VerifiedRollback:
                report['rolled_back']=True
                return report
            if args.apply and report.get('applied'):
                release=report.get('release')
                if release:
                    control.execute('UPDATE serving_corpus SET corpus_id=?,index_id=? WHERE id=1',
                                    (release['corpus_id'],release['index_id']))
                cutoff=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat()
                # Erase expired content; a later source crawl can re-collect it
                # through normal review with a new seven-day storage cycle.
                changed=control.execute('''UPDATE articles SET status='DELETED',payload=?
                    WHERE created_at<? AND status<>'DELETED' ''',
                    (json.dumps(dict(deleted=True,reason='NEWS_RETENTION_7D')),cutoff)).rowcount
                report['queue_articles_erased']=changed
        return report
    finally:await conn.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--apply',action='store_true')
    mode.add_argument('--verify-rollback',action='store_true')
    args=parser.parse_args()
    print(json.dumps(asyncio.run(execute(args))),flush=True)


if __name__=='__main__':main()
