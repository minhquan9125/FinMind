"""Shared PostgreSQL transport for the existing synchronous admin repositories.

The adapter is deliberately limited to the SQL used by these repositories. It
keeps their public/API contract (JSON strings, ISO dates, sqlite.Row-style access)
while storing native JSONB, timestamptz and booleans in PostgreSQL. No DDL runs
at application startup, and a failed PostgreSQL connection never falls back.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from uuid import UUID
from functools import lru_cache
import json
import re

# Facts of the migrated database that cannot change while this process runs.
_known = {}
_worker_connection = ContextVar('admin_worker_connection', default=None)


def configure_connection(conn):
    from psycopg.types.json import set_json_loads
    set_json_loads(lambda value: bytes(value).decode('utf-8'), conn)


@lru_cache(maxsize=4)
def connection_pool(dsn):
    from psycopg_pool import ConnectionPool
    return ConnectionPool(dsn, min_size=0, max_size=8, timeout=10,
                          kwargs={'connect_timeout':8,'application_name':'finmind-shared-admin'},
                          configure=configure_connection, check=ConnectionPool.check_connection,
                          name='finmind-admin-state', open=True)


def postgres_enabled():
    from ..core.config import get_settings
    return get_settings().admin_state_backend == 'postgres'


def database_url():
    from ..core.config import get_settings
    cfg = get_settings()
    secret = cfg.admin_state_database_url
    return secret.get_secret_value() if secret else cfg.database_url


def open_connection(dsn=None):
    import psycopg
    conn = psycopg.connect(dsn or database_url(), connect_timeout=8,
                           application_name='finmind-shared-admin')
    # Existing repositories decode JSON themselves; don't silently change APIs.
    configure_connection(conn)
    return conn


class Row:
    def __init__(self, names, values):
        self._values = [v.isoformat() if isinstance(v, datetime) else str(v) if isinstance(v, UUID) else v for v in values]
        self._data = dict(zip(names, self._values))
    def keys(self): return self._data.keys()
    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else self._data[key]
    def __iter__(self): return iter(self._values)


class Cursor:
    def __init__(self, cursor): self.cursor = cursor
    @property
    def rowcount(self): return self.cursor.rowcount
    def fetchone(self):
        values = self.cursor.fetchone()
        return Row([c.name for c in self.cursor.description], values) if values is not None else None
    def fetchall(self): return list(self)
    def __iter__(self):
        names = [c.name for c in self.cursor.description]
        for values in self.cursor: yield Row(names, values)


def dialect(sql, args, *, version_order='_ordinal'):
    """Translate only known SQLite syntax; all values remain bound parameters."""
    args = list(args)
    if 'INSERT OR IGNORE' in sql.upper():
        sql = re.sub('INSERT OR IGNORE', 'INSERT', sql, flags=re.I).rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
    if version_order not in ('_ordinal', 'version_seq'):
        raise ValueError('Invalid version ordering column')
    sql = sql.replace('ORDER BY rowid DESC', 'ORDER BY '+version_order+' DESC')
    for table in ('budget_versions', 'limit_versions'):
        columns = 'id,created_at,actor,reason,' + ('config' if table == 'budget_versions' else 'values_json')
        sql = re.sub(r'INSERT INTO '+table+r'\s+VALUES', 'INSERT INTO '+table+'('+columns+') VALUES', sql, flags=re.I)
    # SQLite permits unnamed subqueries; support older PostgreSQL versions too.
    sql = re.sub(r'(FROM \([^;]+\))( WHERE category| ORDER BY created_at|$)', r'\1 AS journal\2', sql)
    if 'json_each(r.calls)' in sql:
        sql = sql.replace('json_each(r.calls) j', 'jsonb_array_elements(r.calls) AS j(value)')
        for key in ('input_tokens', 'output_tokens', 'total_tokens'):
            sql = sql.replace(f"json_extract(j.value,'$.usage.{key}')", f"(j.value #>> '{{usage,{key}}}')::bigint")
        sql = sql.replace("json_extract(j.value,'$.usage') IS NULL", "(j.value->'usage' IS NULL OR j.value->'usage' = 'null'::jsonb)")
    sql = sql.replace('json_each(requests.companies)', 'jsonb_array_elements_text(requests.companies) AS company_values(value)')
    sql = sql.replace("json_each(j.details,'$.article_ids')", "jsonb_array_elements_text(j.details->'article_ids')")
    sql = re.sub(r"json_extract\((\w+(?:\.\w+)?),'\$\.([\w.]+)'\)",
                 lambda m: "("+m[1]+" #>> '{"+m[2].replace('.', ',')+"}')", sql)
    if any(table in sql for table in ('gemini_keys', 'gemini_env_keys', 'openai_keys', 'openai_env_keys')):
        sql = re.sub(r'\b(enabled|verified)=([01])\b', lambda m: m[1]+'='+('true' if m[2]=='1' else 'false'), sql)
        if re.search(r'INSERT INTO (?:gemini|openai)_keys(?:\s|\()', sql, re.I):
            args[5], args[6] = bool(args[5]), bool(args[6])
        elif re.search(r'INSERT INTO (?:gemini|openai)_env_keys', sql, re.I): args[1] = bool(args[1])
        elif re.search(r'UPDATE (?:gemini|openai)_keys SET (enabled|verified)=\?', sql, re.I): args[0] = bool(args[0])
    if 'serving_corpus' in sql:
        if sql.startswith('SELECT corpus_id FROM serving_corpus'):
            sql = sql.replace('SELECT corpus_id FROM serving_corpus', 'SELECT corpus_version_id::text AS corpus_id FROM public.admin_serving_corpus')
        elif sql.startswith('INSERT INTO serving_corpus'):
            sql = '''INSERT INTO public.admin_serving_corpus(id,corpus_version_id,index_version_id,updated_by)
                     VALUES(1,?::uuid,?::uuid,'admin:shared-state') ON CONFLICT(id) DO UPDATE SET
                     corpus_version_id=excluded.corpus_version_id,index_version_id=excluded.index_version_id,
                     updated_at=now(),updated_by=excluded.updated_by'''
    # Psycopg interprets percent signs when parameters are supplied, including LIKE.
    sql = sql.replace('%', '%%').replace('?', '%s')
    return sql, args


class Connection:
    postgres = True
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, args=()):
        if sql.strip().upper() == 'BEGIN IMMEDIATE':
            # The enclosing transaction already owns the schema serialization lock.
            return Cursor(self.conn.execute('SELECT 1'))
        version_order = '_ordinal'
        if 'ORDER BY rowid DESC' in sql:
            # Earlier shared deployments use version_seq; the additive import
            # migration uses _ordinal. Preserve the identity order in either
            # schema rather than falling back to ambiguous timestamps or IDs.
            table = next((t for t in ('budget_versions', 'limit_versions') if t in sql), None)
            if table is None:
                raise RuntimeError('ADMIN_STATE_MIGRATION_REQUIRED')
            key = ('columns', database_url(), table)
            if key not in _known:
                _known[key] = {r[0] for r in self.conn.execute(
                    "SELECT attname FROM pg_catalog.pg_attribute WHERE attrelid=%s::regclass "
                    "AND attnum>0 AND NOT attisdropped AND attname IN ('_ordinal','version_seq')",
                    ('research_metrics.'+table,))}
            columns = _known[key]
            if '_ordinal' in columns: version_order = '_ordinal'
            elif 'version_seq' in columns: version_order = 'version_seq'
            else: raise RuntimeError('ADMIN_STATE_MIGRATION_REQUIRED')
        sql, args = dialect(sql, args, version_order=version_order)
        return Cursor(self.conn.execute(sql, args))


@contextmanager
def connect(schema):
    if schema not in ('admin_ops', 'research_metrics'): raise ValueError('Invalid admin schema')
    worker = _worker_connection.get()
    if worker is not None:
        # A disconnected lock owner must not continue writing after another
        # backend is allowed to recover its job.
        worker.execute('SELECT 1')
    dsn = database_url()
    with connection_pool(dsn).connection() as conn:
        with conn.transaction():
            # One round trip (the database is remote); the schema name is one of the two constants above.
            # The advisory lock matches the original BEGIN IMMEDIATE semantics across every backend.
            conn.execute("SET LOCAL lock_timeout = '15s'; SET LOCAL statement_timeout = '30s'; "
                         f"SET LOCAL search_path = {schema}, pg_catalog; "
                         f"SELECT pg_advisory_xact_lock(hashtextextended('finmind:state:{schema}',0))")
            if ('schema', dsn, schema) not in _known:
                if not conn.execute('SELECT to_regclass(%s)', (schema+'.'+('jobs' if schema=='admin_ops' else 'requests'),)).fetchone()[0]:
                    raise RuntimeError('ADMIN_STATE_MIGRATION_REQUIRED')
                _known['schema', dsn, schema] = True
            yield Connection(conn)


def once(name, insert):
    """Run an idempotent first-use insert once per process and database, not on every request."""
    key = ('once', database_url(), name)
    if key not in _known:
        insert()
        _known[key] = True


@contextmanager
def worker_lock(ident):
    """Session lock survives transactions and is released on worker disconnect."""
    with open_connection() as conn:
        conn.autocommit = True
        key = 'finmind:worker:'+ident
        acquired = conn.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))', (key,)).fetchone()[0]
        token = _worker_connection.set(conn) if acquired else None
        try: yield acquired
        finally:
            if token is not None: _worker_connection.reset(token)
            if acquired and not conn.closed: conn.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))', (key,))
