"""Import two legacy SQLite admin databases into empty PostgreSQL schemas.

Dry run is the default. Stop all backend writers before --apply. Existing source
files are opened read-only and never removed. No row contents or secrets print.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
from pathlib import Path

import asyncpg


TABLES = (
    ('admin_ops', 'config', 'control.sqlite', ('id', 'value')),
    ('admin_ops', 'jobs', 'control.sqlite', ('id', 'kind', 'status', 'actor', 'created_at', 'updated_at', 'daily_key', 'details')),
    ('admin_ops', 'articles', 'control.sqlite', ('id', 'job_id', 'digest', 'payload', 'status', 'created_at')),
    ('admin_ops', 'reviews', 'control.sqlite', ('id', 'article_id', 'actor', 'decision', 'note', 'created_at')),
    ('admin_ops', 'job_articles', 'control.sqlite', ('job_id', 'article_id')),
    ('admin_ops', 'audit', 'control.sqlite', ('id', 'actor', 'action', 'resource', 'at')),
    ('research_metrics', 'metadata', 'research-metrics.sqlite', ('key', 'value')),
    ('research_metrics', 'requests', 'research-metrics.sqlite', ('id', 'created_at', 'duration_ms', 'outcome', 'companies', 'response_mode', 'calls', 'known_input', 'known_output', 'known_total', 'unknown_calls', 'details')),
    ('research_metrics', 'budget_versions', 'research-metrics.sqlite', ('id', 'created_at', 'actor', 'reason', 'config')),
    ('research_metrics', 'limit_versions', 'research-metrics.sqlite', ('id', 'created_at', 'actor', 'reason', 'values_json')),
    ('research_metrics', 'eval_runs', 'research-metrics.sqlite', ('id', 'created_at', 'updated_at', 'actor', 'status', 'total', 'done', 'summary')),
    ('research_metrics', 'eval_results', 'research-metrics.sqlite', ('id', 'run_id', 'position', 'qid', 'data')),
    ('research_metrics', 'gemini_keys', 'research-metrics.sqlite', ('id', 'label', 'secret_enc', 'fingerprint', 'last4', 'enabled', 'verified', 'created_at', 'actor')),
    ('research_metrics', 'gemini_env_keys', 'research-metrics.sqlite', ('fingerprint', 'enabled', 'updated_at', 'actor')),
)
JSON_COLUMNS = {'value', 'details', 'payload', 'companies', 'calls', 'config', 'values_json', 'summary', 'data'}
JSON_TABLES = {'admin_ops.config', 'admin_ops.jobs', 'admin_ops.articles',
               'research_metrics.requests', 'research_metrics.budget_versions',
               'research_metrics.limit_versions', 'research_metrics.eval_runs', 'research_metrics.eval_results'}
BOOL_COLUMNS = {'enabled', 'verified'}
IDENTITY_TABLES = ('admin_ops.reviews', 'admin_ops.audit', 'research_metrics.eval_results',
                   'research_metrics.budget_versions', 'research_metrics.limit_versions')


def source_rows(root):
    sources = {}
    try:
        for name in ('control.sqlite', 'research-metrics.sqlite'):
            path = (root / name).resolve(strict=True)
            sources[name] = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
            sources[name].row_factory = sqlite3.Row
        for schema, table, file, columns in TABLES:
            conn = sources[file]
            available = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
            if not available:
                raise ValueError(f'MISSING_SOURCE_TABLE: {file}:{table}')
            missing = set(columns) - available
            if missing - ({'details'} if table == 'requests' else set()):
                raise ValueError(f'MISSING_SOURCE_COLUMNS: {file}:{table}: {sorted(missing)}')
            selected = ','.join(f'"{col}"' if col in available else "'{}' AS details" for col in columns)
            if table in {'budget_versions', 'limit_versions'}:
                selected += ',rowid AS version_seq'
            yield schema, table, columns, [dict(row) for row in conn.execute(f'SELECT {selected} FROM "{table}"')]
    finally:
        for conn in sources.values():
            conn.close()


async def import_rows(root, url, apply):
    snapshots = list(source_rows(root))
    for schema, table, _, rows in snapshots:
        print(f'{schema}.{table}: {len(rows)} source rows')
    if not apply:
        print('DRY RUN: no PostgreSQL writes')
        return
    if not url:
        raise ValueError('ADMIN_STATE_DATABASE_URL_REQUIRED')
    conn = await asyncpg.connect(url, timeout=15)
    try:
        await conn.set_type_codec('timestamptz', schema='pg_catalog', encoder=str, decoder=str, format='text')
        await conn.set_type_codec('jsonb', schema='pg_catalog', encoder=str, decoder=str, format='text')
        await conn.set_type_codec('bool', schema='pg_catalog', encoder=lambda v: 't' if v else 'f',
                                  decoder=lambda v: v == 't', format='text')
        async with conn.transaction():
            for schema, table, _, _ in snapshots:
                target = f'{schema}.{table}'
                count = await conn.fetchval(f'SELECT count(*) FROM {target}')
                if count:
                    raise ValueError(f'TARGET_NOT_EMPTY: {target} has {count} rows')
            for schema, table, columns, rows in snapshots:
                target = f'{schema}.{table}'
                for row in rows:
                    names = list(columns)
                    if table in {'budget_versions', 'limit_versions'}:
                        names.append('version_seq')
                    values = [row[name] for name in names]
                    placeholders = ','.join(f'${i}' for i in range(1, len(names) + 1))
                    casts = []
                    for i, name in enumerate(names, 1):
                        if target in JSON_TABLES and name in JSON_COLUMNS:
                            casts.append(f'${i}::jsonb')
                        else:
                            casts.append(f'${i}')
                    sql = f"INSERT INTO {target} ({','.join(names)}) VALUES ({','.join(casts)})"
                    await conn.execute(sql, *values)
                actual = await conn.fetchval(f'SELECT count(*) FROM {target}')
                if actual != len(rows):
                    raise ValueError(f'COUNT_MISMATCH: {target}: {actual} != {len(rows)}')
            for table in IDENTITY_TABLES:
                column = 'version_seq' if table.endswith('_versions') else 'id'
                sequence = await conn.fetchval('SELECT pg_get_serial_sequence($1,$2)', table, column)
                maximum = await conn.fetchval(f'SELECT max({column}) FROM {table}')
                if maximum is not None:
                    await conn.execute('SELECT setval($1::regclass,$2,true)', sequence, maximum)
            # The shared pointer is intentionally not overwritten: it may already
            # refer to a newer corpus. Check it explicitly during cutover.
        print('COMMITTED: all 14 table counts match; identity sequences advanced')
    finally:
        await conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('outputs/admin-ingestion'))
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not args.apply:
        for schema, table, _, rows in source_rows(args.root):
            print(f'{schema}.{table}: {len(rows)} source rows')
        print('DRY RUN: no PostgreSQL writes')
    else:
        asyncio.run(import_rows(args.root, os.environ.get('ADMIN_STATE_DATABASE_URL'), True))


if __name__ == '__main__':
    main()
