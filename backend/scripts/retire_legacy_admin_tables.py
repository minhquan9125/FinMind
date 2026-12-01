"""Retire only the exact empty legacy tables audited for admin migration.

Dry-run by default. Keeps research_chat.schema_migrations and all ingestion,
graph/source/auth tables. Apply verifies a backup first, requires the new
state migration, locks targets, refuses nonempty tables or external FKs and
uses DROP RESTRICT (never CASCADE) in one transaction.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import psycopg
from psycopg import sql
try:
    from .migrate_admin_state import operator_dsn, backup_postgres, MIGRATION
except ImportError:  # Direct CLI invocation.
    from migrate_admin_state import operator_dsn, backup_postgres, MIGRATION

TARGETS = '''queries query_companies retrieval_results gate_decisions gate_decision_evidence
answers claims citations claim_verifications reason_codes golden_sets golden_questions
golden_question_companies evaluation_runs evaluation_results usage_events audit_logs
system_configs config_versions calc_inputs metric_aliases permissions role_permissions'''.split()


def inspect(conn):
    existing=[]; counts={}
    for name in TARGETS:
        if conn.execute('SELECT to_regclass(%s)',('public.'+name,)).fetchone()[0]:
            existing.append(name)
            counts[name]=conn.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('public',name))).fetchone()[0]
    external=[]
    for source,target in conn.execute("SELECT conrelid::regclass::text,confrelid::regclass::text FROM pg_constraint WHERE contype='f'"):
        source=source.removeprefix('public.');target=target.removeprefix('public.')
        if target in existing and source not in existing: external.append({'source':source,'target':target})
    return existing,counts,external


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--pg-dump')
    p.add_argument('--existing-backup',type=Path,help='Verified backup created by the immediately preceding migration')
    p.add_argument('--existing-backup-sha256')
    p.add_argument('--backup-scope',choices=('full','schema'),default='full')
    p.add_argument('--apply',action='store_true')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    dsn=operator_dsn()
    report={'mode':'apply' if args.apply else 'dry-run','preserve':'research_chat.schema_migrations'}
    if args.apply:
        if args.existing_backup:
            if not args.existing_backup_sha256:raise RuntimeError('Expected backup checksum required')
            with args.existing_backup.open('rb') as archive:
                checksum=hashlib.file_digest(archive,'sha256').hexdigest()
            if checksum!=args.existing_backup_sha256:raise RuntimeError('Backup checksum mismatch')
            report.update(backup_sha256=checksum,backup_file=str(args.existing_backup.resolve()),
                          backup_scope=args.backup_scope)
        else:
            if not args.pg_dump:raise RuntimeError('Full backup executable required')
            report['backup_scope']=args.backup_scope
            report['backup_sha256']=backup_postgres(dsn,args.output/'before-retirement.dump',args.pg_dump,schema_only=args.backup_scope=='schema')
    with psycopg.connect(dsn,connect_timeout=8) as conn:
        with conn.transaction():
            if args.apply:
                conn.execute("SET LOCAL lock_timeout='5s'")
                if not conn.execute("SELECT to_regclass('admin_ops.schema_migrations')").fetchone()[0]:
                    raise RuntimeError('Shared admin migration must be applied first')
                if not conn.execute('SELECT 1 FROM admin_ops.schema_migrations WHERE version=%s',(MIGRATION.stem,)).fetchone():
                    raise RuntimeError('Shared admin migration marker missing')
                existing=[n for n in TARGETS if conn.execute('SELECT to_regclass(%s)',('public.'+n,)).fetchone()[0]]
                if existing:
                    conn.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT').format(
                        sql.SQL(',').join(sql.Identifier('public',n) for n in existing)))
            existing,counts,external=inspect(conn)
            report.update(rows=counts,external_foreign_keys=external,eligible=not any(counts.values()) and not external)
            if args.apply:
                if not report['eligible']:raise RuntimeError('Nonempty legacy table or external dependency; no tables dropped')
                if existing:
                    conn.execute(sql.SQL('DROP TABLE {} RESTRICT').format(sql.SQL(',').join(sql.Identifier('public',n) for n in existing)))
                report['dropped']=existing
    (args.output/'result.json').write_text(json.dumps(report,indent=2),'utf-8')
    print(json.dumps(report))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('Retirement stopped: '+(str(exc) if type(exc) is RuntimeError else type(exc).__name__),file=sys.stderr)
        raise SystemExit(1)
