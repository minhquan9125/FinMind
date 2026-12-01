"""Back up and import local admin SQLite state into shared PostgreSQL.

Dry-run by default. Never overwrites conflicting rows, deletes source files,
changes the shared serving pointer, or prints keys/row contents/connection URLs.
Stop old backends and schedulers before --apply; distribute the same crypto
secret separately to the authorized shared backends before enabling key access.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from urllib.parse import urlsplit, unquote

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
from dotenv import dotenv_values
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

MIGRATION = ROOT/'docker/postgres/migrations/20261129_shared_admin_state.sql'
USER_LINKS = ROOT/'docker/postgres/migrations/20261129_admin_user_links.sql'
USER_ACCESS = ROOT/'docker/postgres/migrations/20261129_admin_user_access.sql'
GROUPS = {
    'control.sqlite': ('admin_ops', ['config','jobs','articles','reviews','job_articles','audit']),
    'research-metrics.sqlite': ('research_metrics', ['metadata','requests','budget_versions','limit_versions',
                                                  'eval_runs','eval_results','gemini_keys','gemini_env_keys'])}
JSON_COLUMNS = {'value','payload','details','companies','calls','config','values_json','summary','data'}
PKS = {'config':['id'],'jobs':['id'],'articles':['id'],'reviews':['id'],'job_articles':['job_id','article_id'],
       'audit':['id'],'metadata':['key'],'requests':['id'],'budget_versions':['id'],'limit_versions':['id'],
       'eval_runs':['id'],'eval_results':['id'],'gemini_keys':['id'],'gemini_env_keys':['fingerprint']}


def operator_dsn():
    dsn = os.environ.get('ADMIN_STATE_MIGRATION_URL')
    if not dsn: dsn = dotenv_values(BACKEND/'.env.operator').get('DATABASE_URL')
    if not dsn: raise RuntimeError('Set ADMIN_STATE_MIGRATION_URL or backend/.env.operator')
    return dsn


def backup_postgres(dsn, output, executable, *, schema_only=False):
    parsed = urlsplit(dsn)
    env = os.environ.copy()
    env.update(PGHOST=parsed.hostname, PGPORT=str(parsed.port or 5432),
               PGUSER=unquote(parsed.username or ''), PGPASSWORD=unquote(parsed.password or ''),
               PGDATABASE=unquote(parsed.path.lstrip('/')), PGCONNECT_TIMEOUT='10')
    # Preserve connection security parameters used by the application.
    from urllib.parse import parse_qs
    options = parse_qs(parsed.query)
    for key in ('sslmode','sslrootcert','sslcert','sslkey'):
        if key in options: env['PG'+key.upper()] = options[key][-1]
    command=[executable,'--format=custom','--no-password','--file',str(output)]
    if schema_only: command.append('--schema-only')
    completed = subprocess.run(command,
                               env=env, capture_output=True)
    if completed.returncode:
        message=completed.stderr.decode('utf-8',errors='replace')
        for secret in (dsn,unquote(parsed.password or '')):
            if secret: message=message.replace(secret,'[REDACTED]')
        output.with_suffix('.error.txt').write_text(message,'utf-8')
        raise RuntimeError('PostgreSQL backup failed; no database changes applied')
    if not output.exists() or output.stat().st_size < 100: raise RuntimeError('Empty PostgreSQL backup')
    with output.open('rb') as archive:
        return hashlib.file_digest(archive,'sha256').hexdigest()


def normalize(value):
    if isinstance(value, datetime): return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, str):
        try:
            if 'T' in value: return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat()
        except ValueError: pass
    return value


def apply_schema(conn):
    checksum = hashlib.sha256(MIGRATION.read_bytes()).hexdigest()
    if conn.execute("SELECT to_regclass('admin_ops.schema_migrations')").fetchone()[0]:
        old = conn.execute('SELECT sha256 FROM admin_ops.schema_migrations WHERE version=%s', (MIGRATION.stem,)).fetchone()
        if old:
            if old[0] != checksum: raise RuntimeError('Applied migration checksum changed')
            return
    conn.execute(MIGRATION.read_text('utf-8'))
    conn.execute('INSERT INTO admin_ops.schema_migrations(version,sha256) VALUES(%s,%s)', (MIGRATION.stem,checksum))


def apply_user_links(conn):
    checksum = hashlib.sha256(USER_LINKS.read_bytes()).hexdigest()
    old = conn.execute('SELECT sha256 FROM admin_ops.schema_migrations WHERE version=%s', (USER_LINKS.stem,)).fetchone()
    if old:
        if old[0] != checksum: raise RuntimeError('Applied user-links migration checksum changed')
        return
    conn.execute(USER_LINKS.read_text('utf-8'))
    conn.execute('INSERT INTO admin_ops.schema_migrations(version,sha256) VALUES(%s,%s)', (USER_LINKS.stem,checksum))


def apply_user_access(conn):
    checksum = hashlib.sha256(USER_ACCESS.read_bytes()).hexdigest()
    old = conn.execute('SELECT sha256 FROM admin_ops.schema_migrations WHERE version=%s', (USER_ACCESS.stem,)).fetchone()
    if old:
        if old[0] != checksum: raise RuntimeError('Applied user-access migration checksum changed')
        return
    conn.execute(USER_ACCESS.read_text('utf-8'))
    conn.execute('INSERT INTO admin_ops.schema_migrations(version,sha256) VALUES(%s,%s)', (USER_ACCESS.stem,checksum))


def import_table(conn, source, schema, table):
    rows = source.execute('SELECT * FROM "'+table+'" ORDER BY rowid').fetchall()
    columns = [r[1] for r in source.execute('PRAGMA table_info("'+table+'")')]
    # Version order must follow SQLite rowid even when timestamps are identical.
    inserted = 0
    target = sql.Identifier(schema,table)
    keys = PKS[table]
    # Read only the target keys present in this source, once per table. Batch
    # writes below avoid thousands of network round trips over an SSH tunnel.
    source_ids = list(dict.fromkeys(row[columns.index(keys[0])] for row in rows))
    current = conn.execute(sql.SQL('SELECT {} FROM {} WHERE {} = ANY(%s)').format(
        sql.SQL(',').join(map(sql.Identifier,columns)),target,sql.Identifier(keys[0])),(source_ids,)).fetchall() if source_ids else []
    existing = {tuple(row[columns.index(k)] for k in keys): row for row in current}
    pending=[]
    for row in rows:
        values = dict(zip(columns,row))
        for key in columns:
            if key in JSON_COLUMNS and not (table=='metadata' and key=='value'):
                values[key] = json.loads(values[key]) if values[key] is not None else None
            if key in ('enabled','verified'): values[key] = bool(values[key])
        old = existing.get(tuple(values[k] for k in keys))
        if old is not None:
            if any(normalize(old[i]) != normalize(values[k]) for i,k in enumerate(columns)):
                raise RuntimeError('Existing row conflict in '+schema+'.'+table+'; import rolled back')
            continue
        params = [Jsonb(values[k]) if k in JSON_COLUMNS and not(table=='metadata' and k=='value') else values[k] for k in columns]
        pending.append(params)
        inserted += 1
    if pending:
        with conn.cursor() as cursor:
            cursor.executemany(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(target,
                sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder() for _ in columns)),pending)
    if table in ('reviews','audit','eval_results'):
        conn.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s,'id'), greatest(coalesce(max(id),0),1), max(id) IS NOT NULL) FROM {}").format(target),(schema+'.'+table,))
    return {'source_rows':len(rows),'inserted':inserted,'already_present':len(rows)-inserted}


def adopt_empty_bootstrap(conn):
    """Replace only startup defaults in an otherwise empty, unimported state DB."""
    if conn.execute("SELECT to_regclass('admin_ops.schema_migrations')").fetchone()[0]:
        if conn.execute('SELECT count(*) FROM admin_ops.schema_migrations').fetchone()[0]:
            raise RuntimeError('Bootstrap adoption is only valid before the first import')
    for filename,(schema,tables) in GROUPS.items():
        for table in tables:
            if table in ('config','metadata'):continue
            if conn.execute(sql.SQL('SELECT count(*) FROM {}.{}').format(sql.Identifier(schema),sql.Identifier(table))).fetchone()[0]:
                raise RuntimeError('Existing admin state must be reconciled; bootstrap adoption refused')
    if conn.execute("SELECT count(*) FROM research_metrics.metadata WHERE key<>'tracking_started_at'").fetchone()[0]:
        raise RuntimeError('Unknown existing metadata; bootstrap adoption refused')
    from src.documents.admin_ingestion import DEFAULT
    config=conn.execute('SELECT value FROM admin_ops.config WHERE id=1').fetchone()
    if config:
        value=json.loads(config[0]) if isinstance(config[0],str) else config[0]
        if value!=DEFAULT:raise RuntimeError('Existing source configuration is not a bootstrap default')
    conn.execute('DELETE FROM admin_ops.config WHERE id=1')
    conn.execute("DELETE FROM research_metrics.metadata WHERE key='tracking_started_at'")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT/'outputs/admin-ingestion')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pg-dump', default=shutil.which('pg_dump'))
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup-scope',choices=('full','schema'),default='full',
                        help='Schema plus SQLite snapshots suffices for additive import; no existing PG row is overwritten')
    parser.add_argument('--schema-only', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {'mode':'apply' if args.apply else 'dry-run','tables':{}}
    sources = {}
    try:
        for filename,(schema,tables) in GROUPS.items():
            path = args.source/filename
            if args.schema_only: continue
            if not path.exists(): raise RuntimeError('Missing SQLite source: '+filename)
            original = sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
            snapshot = args.output/filename
            if snapshot.exists(): raise RuntimeError('Use a new output directory for each run')
            with sqlite3.connect(snapshot) as dest: original.backup(dest)
            original.close()
            source = sqlite3.connect(snapshot.resolve().as_uri()+'?mode=ro',uri=True)
            if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise RuntimeError('SQLite integrity check failed')
            if args.apply:
                active_table = 'jobs' if filename == 'control.sqlite' else 'eval_runs'
                exists = source.execute("SELECT 1 FROM sqlite_master WHERE name=?",(active_table,)).fetchone()
                if exists and source.execute('SELECT 1 FROM '+active_table+" WHERE status IN ('QUEUED','RUNNING') LIMIT 1").fetchone():
                    raise RuntimeError('Stop or finish active work before importing SQLite state')
            sources[filename] = source
            for table in tables:
                exists=source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
                summary['tables'][schema+'.'+table] = {'source_rows':source.execute('SELECT count(*) FROM "'+table+'"').fetchone()[0]} if exists else {'source_rows':0,'not_created_locally':True}
            if filename=='control.sqlite':
                summary['local_serving_pointer_present'] = bool(source.execute('SELECT 1 FROM serving_corpus').fetchone())
                summary['serving_pointer_policy'] = 'Keep existing public.admin_serving_corpus; never overwrite automatically'
        if args.apply:
            if not args.pg_dump: raise RuntimeError('pg_dump is required before apply')
            dsn=operator_dsn()
            summary['postgres_backup_scope']=args.backup_scope
            summary['postgres_backup_sha256'] = backup_postgres(dsn,args.output/'before.dump',args.pg_dump,schema_only=args.backup_scope=='schema')
            with psycopg.connect(dsn,connect_timeout=8) as conn:
                with conn.transaction():
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('finmind:admin-state-migration',0))")
                    apply_schema(conn)
                    for filename,(schema,tables) in GROUPS.items():
                        if args.schema_only: continue
                        for table in tables:
                            if summary['tables'][schema+'.'+table].get('not_created_locally'): continue
                            summary['tables'][schema+'.'+table] = import_table(conn,sources[filename],schema,table)
                    apply_user_links(conn)
                    apply_user_access(conn)
                    # Grant only the shared-state objects to the configured application roles.
                    cfg=dotenv_values(BACKEND/'.env')
                    dsns=[cfg.get('DATABASE_URL'),cfg.get('ADMIN_INGEST_DATABASE_URL'),cfg.get('ADMIN_STATE_DATABASE_URL')]
                    roles={unquote(urlsplit(d).username or '') for d in dsns if d}
                    for role in roles:
                        if not conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone(): continue
                        for schema in ('admin_ops','research_metrics'):
                            conn.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
                            conn.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
                            conn.execute(sql.SQL('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
                        conn.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE ON public.admin_serving_corpus TO {}').format(sql.Identifier(role)))
                        conn.execute(sql.SQL('GRANT EXECUTE ON FUNCTION admin_ops.update_user_access(uuid,uuid,boolean,text[],timestamptz,text) TO {}').format(sql.Identifier(role)))
            summary['committed'] = True
        (args.output/'result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),'utf-8')
        print(json.dumps(summary,ensure_ascii=False))
    finally:
        for conn in sources.values(): conn.close()


if __name__=='__main__':
    try: main()
    except Exception as exc:
        # Row contents and connection details never go to the terminal.
        print('Migration stopped: '+(str(exc) if type(exc) is RuntimeError else type(exc).__name__),file=sys.stderr)
        raise SystemExit(1)
