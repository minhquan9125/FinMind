"""Provision a bounded admin-state/index writer; keep application auth separate.

Creates its own credentials once, stores them only in private .env files, and
adds role-specific RLS policies without disabling any existing policies. Dry-run
unless --apply is given. Run after complete_admin_cutover.py.
"""
import argparse
import json
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit,quote,unquote
import psycopg
from psycopg import sql
from dotenv import set_key
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.migrate_admin_state import operator_dsn,BACKEND

WRITER='finmind_admin_writer_v1'
TABLES=('raw_payloads','documents','text_chunks','index_versions','corpus_versions',
        'corpus_documents','corpus_facts','corpus_prices','admin_serving_corpus')


def writer_grants(c, role):
    c.execute(sql.SQL('GRANT CONNECT ON DATABASE finmind TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT USAGE ON SCHEMA public,admin_ops,research_metrics TO {}').format(sql.Identifier(role)))
    for schema in ('admin_ops','research_metrics'):
        c.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
        c.execute(sql.SQL('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
    for table in TABLES:
        c.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE ON public.{} TO {}').format(sql.Identifier(table),sql.Identifier(role)))
        policy='admin_writer_service'
        c.execute(sql.SQL('DROP POLICY IF EXISTS {} ON public.{}').format(sql.Identifier(policy),sql.Identifier(table)))
        c.execute(sql.SQL('CREATE POLICY {} ON public.{} FOR ALL TO {} USING(true) WITH CHECK(true)').format(sql.Identifier(policy),sql.Identifier(table),sql.Identifier(role)))
    # Existing read-only corpus policies cover source reconstruction and metadata.
    c.execute(sql.SQL('GRANT finmind_graph_reader TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT SELECT ON public.users TO {}').format(sql.Identifier(role)))
    c.execute('DROP POLICY IF EXISTS admin_actor_lookup ON public.users')
    c.execute(sql.SQL('CREATE POLICY admin_actor_lookup ON public.users FOR SELECT TO {} USING(true)').format(sql.Identifier(role)))


def provision(output, *, apply=False):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    from src.core.config import get_settings
    cfg=get_settings();runtime=urlsplit(cfg.database_url);operator=urlsplit(operator_dsn())
    if (runtime.hostname,runtime.port,runtime.path)!=(operator.hostname,operator.port,operator.path) or runtime.path!='/finmind':
        raise RuntimeError('Expected the same finmind database for operator and runtime')
    report={'applied':False,'writer_role':WRITER,'main_runtime_role':runtime.username,'superuser':False,'bypassrls':False}
    if apply:
        with psycopg.connect(operator_dsn(),connect_timeout=8) as c:
            c.execute("SET LOCAL lock_timeout='15s'")
            exists=c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(WRITER,)).fetchone()
            if exists:
                configured=urlsplit(cfg.admin_ingest_database_url.get_secret_value()) if cfg.admin_ingest_database_url else None
                if not configured or configured.username!=WRITER:raise RuntimeError('Existing writer credentials must be supplied through ADMIN_INGEST_DATABASE_URL')
                writer_url=cfg.admin_ingest_database_url.get_secret_value()
            else:
                password=secrets.token_urlsafe(36)
                host=runtime.hostname+(':'+str(runtime.port) if runtime.port else '')
                writer_url=urlunsplit(runtime._replace(netloc=quote(WRITER,safe='')+':'+quote(password,safe='')+'@'+host))
                # Recovery copy is private and never included in receipts/tool output.
                (output/'writer.private.env').write_text('ADMIN_INGEST_DATABASE_URL='+writer_url+'\n','utf-8')
                c.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}').format(sql.Identifier(WRITER),sql.Literal(password)))
            writer_grants(c,WRITER)
            # Remove broad attempted index grants from the auth connection. Its
            # existing inherited read grants and chat-owner RLS remain intact.
            main_role=unquote(runtime.username)
            for table in TABLES:
                c.execute(sql.SQL('REVOKE INSERT,UPDATE ON public.{} FROM {}').format(sql.Identifier(table),sql.Identifier(main_role)))
            for schema in ('admin_ops','research_metrics'):
                c.execute(sql.SQL('REVOKE INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {} FROM {}').format(sql.Identifier(schema),sql.Identifier(main_role)))
            report['role_flags']=c.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=%s',(WRITER,)).fetchone()
        set_key(str(BACKEND/'.env'),'ADMIN_INGEST_DATABASE_URL',writer_url)
        set_key(str(BACKEND/'.env'),'ADMIN_STATE_DATABASE_URL',writer_url)
        report['applied']=True
    (output/'writer-result.json').write_text(json.dumps(report,indent=2),'utf-8')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    report=provision(args.output,apply=args.apply)
    print(json.dumps(report))


if __name__=='__main__':main()
