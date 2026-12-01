"""Snapshot and atomically import admin state, link users, and grant runtime access.

Dry-run by default. --apply requires an explicit output directory and a pg_dump
client in the named existing Docker container. No full database copy is needed:
the backup covers the two state schemas being changed. Published data is untouched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from urllib.parse import urlsplit,unquote

import psycopg
from psycopg import sql
from dotenv import set_key
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.migrate_admin_state import (ROOT,BACKEND,GROUPS,operator_dsn,apply_schema,apply_user_links,apply_user_access,
                                 import_table,adopt_empty_bootstrap,normalize,PKS,JSON_COLUMNS)


def snapshot_source(source, output):
    sources={}
    for name,(_,tables) in GROUPS.items():
        path=source/name
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as origin:
            with sqlite3.connect(output/name) as target:origin.backup(target)
        snap=sqlite3.connect((output/name).resolve().as_uri()+'?mode=ro',uri=True)
        if snap.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('Invalid SQLite snapshot')
        active='jobs' if name=='control.sqlite' else 'eval_runs'
        if snap.execute(f"SELECT count(*) FROM {active} WHERE status IN ('QUEUED','RUNNING')").fetchone()[0]:
            raise RuntimeError('Source contains active jobs; stop/finish them before cutover')
        sources[name]=snap
    return sources


def backup_state(dsn, container, output):
    u=urlsplit(dsn);env=os.environ.copy()
    env.update(PGHOST='host.docker.internal' if u.hostname in ('localhost','127.0.0.1') else u.hostname,
               PGPORT=str(u.port or 5432),PGUSER=unquote(u.username or ''),
               PGPASSWORD=unquote(u.password or ''),PGDATABASE=u.path.lstrip('/'),PGCONNECT_TIMEOUT='10')
    archive=output/'state-before.dump'
    command=['docker','exec']
    for key in ('PGHOST','PGPORT','PGUSER','PGPASSWORD','PGDATABASE','PGCONNECT_TIMEOUT'):command+=['-e',key]
    command += [container,'pg_dump','--no-password','--format=custom','--schema=admin_ops','--schema=research_metrics']
    with archive.open('wb') as dest,(output/'backup.stderr.txt').open('wb') as errors:
        result=subprocess.run(command,env=env,stdout=dest,stderr=errors)
    if result.returncode:raise RuntimeError('State snapshot failed; no changes applied')
    with archive.open('rb') as source,(output/'backup-verify.stderr.txt').open('wb') as errors:
        result=subprocess.run(['docker','exec','-i',container,'pg_restore','--file=/dev/null'],stdin=source,stdout=subprocess.DEVNULL,stderr=errors)
    if result.returncode:raise RuntimeError('State snapshot validation failed; no changes applied')
    with archive.open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()


def verify_import(c,sources):
    result={}
    for name,(schema,tables) in GROUPS.items():
        source=sources[name]
        for table in tables:
            cols=[r[1] for r in source.execute(f'PRAGMA table_info("{table}")')]
            originals=source.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            selected=c.execute(sql.SQL('SELECT {} FROM {}.{}').format(sql.SQL(',').join(map(sql.Identifier,cols)),sql.Identifier(schema),sql.Identifier(table))).fetchall()
            positions=[cols.index(k) for k in PKS[table]]
            by_id={tuple(row[i] for i in positions):row for row in selected}
            matched=0
            for row in originals:
                values=list(row)
                for i,key in enumerate(cols):
                    if key in JSON_COLUMNS and not(table=='metadata' and key=='value') and values[i] is not None:values[i]=json.loads(values[i])
                    if key in ('enabled','verified'):values[i]=bool(values[i])
                target=by_id.get(tuple(row[i] for i in positions))
                if target is None or any(normalize(a)!=normalize(b) for a,b in zip(values,target)):
                    raise RuntimeError('Imported data mismatch: '+schema+'.'+table)
                matched+=1
            result[schema+'.'+table]={'source_rows':len(originals),'target_rows':len(selected),'matching_source_rows':matched}
    return result


def grant_runtime(c, role):
    for schema in ('admin_ops','research_metrics'):
        c.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
        c.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
        c.execute(sql.SQL('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(role)))
    for table in ('raw_payloads','documents','text_chunks','index_versions','corpus_versions','corpus_documents','corpus_facts','corpus_prices','admin_serving_corpus'):
        c.execute(sql.SQL('GRANT SELECT,INSERT,UPDATE ON public.{} TO {}').format(sql.Identifier(table),sql.Identifier(role)))
    c.execute(sql.SQL('GRANT SELECT,UPDATE ON public.users,public.sessions TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT SELECT,INSERT,DELETE ON public.user_roles TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT SELECT ON public.roles TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT finmind_chat_runtime TO {}').format(sql.Identifier(role)))
    c.execute(sql.SQL('GRANT EXECUTE ON FUNCTION admin_ops.update_user_access(uuid,uuid,boolean,text[],timestamptz,text) TO {}').format(sql.Identifier(role)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source',type=Path,default=ROOT/'outputs/admin-ingestion')
    parser.add_argument('--backup-container',default='finmind-test-pg')
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    sources=snapshot_source(args.source,args.output)
    report={'applied':False,'database':'finmind','source_files_preserved':True,'tables':{}}
    try:
        from src.core.config import get_settings
        from src.b1_answering.providers.key_store import _cipher,fingerprint
        settings=get_settings();runtime=settings.database_url;u=urlsplit(runtime);dsn=operator_dsn();operator=urlsplit(dsn)
        if (u.hostname,u.port,u.path)!=(operator.hostname,operator.port,operator.path) or u.path!='/finmind':
            raise RuntimeError('Operator and runtime must both target the requested finmind database')
        for encrypted,digest in sources['research-metrics.sqlite'].execute('SELECT secret_enc,fingerprint FROM gemini_keys'):
            if fingerprint(_cipher(settings.gemini_keys_secret.get_secret_value()).decrypt(encrypted.encode()).decode())!=digest:
                raise RuntimeError('Managed key encryption mismatch')
        report['managed_keys_verified']=True
        for name,(schema,tables) in GROUPS.items():
            for table in tables:report['tables'][schema+'.'+table]={'source_rows':sources[name].execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]}
        if args.apply:
            report['state_backup_sha256']=backup_state(dsn,args.backup_container,args.output)
            with psycopg.connect(dsn,connect_timeout=8) as c:
                c.execute("SET LOCAL lock_timeout='15s'")
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended('finmind:admin-state-migration',0))")
                for schema in ('admin_ops','research_metrics'):
                    c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('finmind:state:'+schema,))
                before=c.execute('SELECT corpus_version_id,index_version_id FROM public.admin_serving_corpus WHERE id=1').fetchone()
                marker=c.execute("SELECT to_regclass('admin_ops.schema_migrations')").fetchone()[0]
                if marker is None or c.execute('SELECT count(*) FROM admin_ops.schema_migrations').fetchone()[0]==0:
                    adopt_empty_bootstrap(c)
                apply_schema(c)
                for name,(schema,tables) in GROUPS.items():
                    for table in tables:import_table(c,sources[name],schema,table)
                apply_user_links(c)
                apply_user_access(c)
                grant_runtime(c,unquote(u.username))
                report['tables']=verify_import(c,sources)
                after=c.execute('SELECT corpus_version_id,index_version_id FROM public.admin_serving_corpus WHERE id=1').fetchone()
                if before!=after:raise RuntimeError('Serving corpus must not change during import')
                report['serving_corpus_preserved']=True
            report['applied']=True
            # Persist the import receipt before provisioning. A provisioning
            # failure must never obscure a successfully committed import.
            (args.output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
            envfile=BACKEND/'.env'
            set_key(str(envfile),'ADMIN_STATE_BACKEND','postgres')
            from scripts.provision_admin_writer import provision
            report['writer']=provision(args.output,apply=True)
            report['runtime_role']=unquote(u.username);report['runtime_configured']=True
        (args.output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
        print(json.dumps({'applied':report['applied'],'tables':report['tables'],'report':str(args.output/'result.json')},ensure_ascii=False))
    finally:
        for source in sources.values():source.close()


if __name__=='__main__':main()
