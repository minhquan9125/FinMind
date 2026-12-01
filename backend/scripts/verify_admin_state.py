"""Read-only comparison of imported PostgreSQL rows to SQLite backup snapshots."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import psycopg
from psycopg import sql
try:
    from .migrate_admin_state import GROUPS, JSON_COLUMNS, PKS, operator_dsn, normalize
except ImportError:
    from migrate_admin_state import GROUPS, JSON_COLUMNS, PKS, operator_dsn, normalize


def canonical(value):
    if isinstance(value,dict):return {k:canonical(v) for k,v in value.items()}
    if isinstance(value,list):return [canonical(v) for v in value]
    return normalize(value)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();report={'access':'read-only','tables':{},'matched':True}
    with psycopg.connect(operator_dsn(),connect_timeout=8) as c:
        c.read_only=True
        for filename,(schema,tables) in GROUPS.items():
            source=sqlite3.connect((args.source/filename).resolve().as_uri()+'?mode=ro',uri=True)
            try:
                for table in tables:
                    if not source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():continue
                    cols=[r[1] for r in source.execute('PRAGMA table_info("'+table+'")')]
                    rows=source.execute('SELECT * FROM "'+table+'" ORDER BY rowid').fetchall()
                    keys=PKS[table]
                    ids=list(dict.fromkeys(row[cols.index(keys[0])] for row in rows))
                    found=c.execute(sql.SQL('SELECT {} FROM {} WHERE {}=ANY(%s)').format(
                        sql.SQL(',').join(map(sql.Identifier,cols)),sql.Identifier(schema,table),sql.Identifier(keys[0])),(ids,)).fetchall() if ids else []
                    mapped={tuple(row[cols.index(k)] for k in keys):row for row in found}
                    matches=0
                    for row in rows:
                        values=list(row)
                        for i,k in enumerate(cols):
                            if k in JSON_COLUMNS and not(table=='metadata' and k=='value'):values[i]=json.loads(values[i]) if values[i] is not None else None
                            if k in ('enabled','verified'):values[i]=bool(values[i])
                        old=mapped.get(tuple(row[cols.index(k)] for k in keys))
                        matches+=int(old is not None and canonical(list(old))==canonical(values))
                    total=c.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(schema,table))).fetchone()[0]
                    report['tables'][schema+'.'+table]={'source_rows':len(rows),'target_rows':total,'matching_source_rows':matches}
                    report['matched'] &= matches==len(rows)
            finally:source.close()
        report['chat_migration_table_kept']=bool(c.execute("SELECT to_regclass('research_chat.schema_migrations')").fetchone()[0])
    args.output.write_text(json.dumps(report,indent=2),'utf-8')
    print(json.dumps(report))
    return 0 if report['matched'] else 1


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        print('Verification stopped: '+type(exc).__name__,file=sys.stderr)
        raise SystemExit(1)
