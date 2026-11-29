"""Synchronous transaction facade for the existing admin services over asyncpg.

The SQL surface is deliberately narrow: callers keep their SQLite-style row and
parameter API while PostgreSQL owns all state when ADMIN_STATE_BACKEND=postgres.
"""
from __future__ import annotations

import asyncio
import re
import threading

import asyncpg

from ..core.config import get_settings

_loop = None
_loop_lock = threading.Lock()


def enabled():
    return get_settings().admin_state_backend == 'postgres'


def _event_loop():
    global _loop
    with _loop_lock:
        if _loop is None:
            ready = threading.Event()

            def run():
                global _loop
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                _loop = loop
                ready.set()
                loop.run_forever()

            threading.Thread(target=run, name='admin-pg-loop', daemon=True).start()
            ready.wait()
        return _loop


def _await(coro):
    return asyncio.run_coroutine_threadsafe(coro, _event_loop()).result(timeout=60)


def _placeholders(sql):
    """Convert qmark parameters without touching SQL quoted literals."""
    out, quote, pos, n = [], None, 0, 0
    while pos < len(sql):
        char = sql[pos]
        if quote:
            out.append(char)
            if char == quote:
                if pos + 1 < len(sql) and sql[pos + 1] == quote:
                    out.append(quote)
                    pos += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
            out.append(char)
        elif char == '?':
            n += 1
            out.append(f'${n}')
        else:
            out.append(char)
        pos += 1
    return ''.join(out)


def _sql(sql):
    sql = sql.strip()
    ignored = bool(re.match(r'INSERT\s+OR\s+IGNORE\s+INTO\b', sql, re.I))
    if ignored:
        sql = re.sub(r'INSERT\s+OR\s+IGNORE\s+INTO\b', 'INSERT INTO', sql, count=1, flags=re.I)
        sql += ' ON CONFLICT DO NOTHING'
    sql = re.sub(r'\browid\b', 'version_seq', sql, flags=re.I)
    sql = re.sub(r'\b(enabled|verified)\s*=\s*([01])\b',
                 lambda m: f"{m[1]}={'true' if m[2] == '1' else 'false'}", sql, flags=re.I)
    # SQLite JSON1 paths used by the admin pages. PostgreSQL JSONB remains the
    # stored type; text extraction keeps the old JSON decoding contract.
    sql = re.sub(r"json_extract\((\w+(?:\.\w+)?),\s*'\$\.([\w.]+)'\)",
                 lambda m: f"({('j.value::jsonb' if m[1] == 'j.value' else m[1])} #>> '{{{','.join(m[2].split('.'))}}}')",
                 sql, flags=re.I)
    sql = re.sub(r"json_each\((\w+(?:\.\w+)?),\s*'\$\.([\w.]+)'\)\s+(\w+)",
                 lambda m: f"jsonb_array_elements_text({m[1]} #> '{{{','.join(m[2].split('.'))}}}') AS {m[3]}(value)",
                 sql, flags=re.I)
    sql = re.sub(r'json_each\((\w+(?:\.\w+)?)\)\s+(j|member)\b',
                 r'jsonb_array_elements_text(\1) AS \2(value)', sql, flags=re.I)
    sql = re.sub(r'json_each\((\w+(?:\.\w+)?)\)',
                 r'jsonb_array_elements_text(\1) AS member(value)', sql, flags=re.I)
    sql = re.sub(r"(\(j\.value::jsonb #>> '\{usage,(?:input_tokens|output_tokens|total_tokens)\}'\))",
                 r'(\1::integer)', sql, flags=re.I)
    return _placeholders(sql)


class Row:
    def __init__(self, record):
        self._data = dict(record)
        self._values = tuple(record.values())

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else self._data[key]

    def __iter__(self):
        return iter(self._values)

    def keys(self):
        return self._data.keys()

    def __len__(self):
        return len(self._data)


class Result:
    def __init__(self, rows=(), rowcount=0):
        self.rows = [Row(r) for r in rows]
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class PgSession:
    def __init__(self, schema, *, serialize=False):
        if schema not in {'admin_ops', 'research_metrics'}:
            raise ValueError('INVALID_ADMIN_SCHEMA')
        self.schema = schema
        self.serialize = serialize
        self.conn = None
        self.tx = None

    async def _open(self):
        settings = get_settings()
        url = settings.admin_state_database_url or settings.admin_ingest_database_url
        if not url:
            raise ValueError('ADMIN_STATE_DATABASE_URL_REQUIRED')
        self.conn = await asyncpg.connect(url.get_secret_value(), timeout=15)
        try:
            await self.conn.set_type_codec('timestamptz', schema='pg_catalog',
                                           encoder=str, decoder=str, format='text')
            await self.conn.set_type_codec('jsonb', schema='pg_catalog',
                                           encoder=str, decoder=str, format='text')
            await self.conn.set_type_codec('bool', schema='pg_catalog',
                                           encoder=lambda v: 't' if v else 'f',
                                           decoder=lambda v: v == 't', format='text')
            self.tx = self.conn.transaction()
            await self.tx.start()
            await self.conn.execute(f'SET LOCAL search_path TO {self.schema}, public')
            if self.serialize:
                await self.conn.execute("SELECT pg_advisory_xact_lock(hashtext('finmind-admin-jobs'))")
        except BaseException:
            await self.conn.close()
            raise

    def __enter__(self):
        _await(self._open())
        return self

    def __exit__(self, typ, value, tb):
        async def close():
            try:
                if typ:
                    await self.tx.rollback()
                else:
                    await self.tx.commit()
            finally:
                await self.conn.close()
        _await(close())

    def execute(self, sql, params=()):
        if sql.strip().upper() == 'BEGIN IMMEDIATE':
            _await(self.conn.execute("SELECT pg_advisory_xact_lock(hashtext('finmind-admin-config'))"))
            return Result()
        compiled = _sql(sql)
        async def query():
            if re.match(r'\s*(SELECT|WITH)\b', compiled, re.I):
                return Result(await self.conn.fetch(compiled, *params))
            tag = await self.conn.execute(compiled, *params)
            return Result(rowcount=int(tag.rsplit(' ', 1)[-1]) if tag.rsplit(' ', 1)[-1].isdigit() else 0)
        return _await(query())

    def executescript(self, script):
        raise RuntimeError('PostgreSQL schema must be installed by migration before starting the backend')
