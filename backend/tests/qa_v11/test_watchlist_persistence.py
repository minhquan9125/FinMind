"""Run actual watchlist SQL on disposable SQLite tables through FastAPI routes.

PostgreSQL-only now() is supplied as a test database function. The original
query strings, parameter bindings, unique keys and owner filters are exercised.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import sqlite3
import re
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.api.routers import watchlist
from src.auth.authorization import Principal, current_principal
from src.core.db import get_pool


class Connection:
    def __init__(self, database):
        self.database = database

    async def fetch(self, sql, *args):
        return self.database.execute(sql, tuple(str(arg) for arg in args)).fetchall()

    async def fetchval(self, sql, *args):
        row = self.database.execute(sql, tuple(str(arg) for arg in args)).fetchone()
        return None if row is None else row[0]

    async def execute(self, sql, *args):
        # Keep the original join/filter predicates while adapting DELETE USING,
        # which SQLite does not support, to its equivalent correlated subquery.
        match = re.fullmatch(r'\s*DELETE FROM public\.watchlists w USING public\.companies c\s+WHERE (.+)',
                             sql, flags=re.DOTALL)
        if match:
            sql = 'DELETE FROM public.watchlists AS w WHERE EXISTS (SELECT 1 FROM public.companies AS c WHERE ' + match[1] + ')'
        self.database.execute(sql, tuple(str(arg) for arg in args))
        self.database.commit()


class Pool:
    def __init__(self, db):
        self.connection = Connection(db)

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


@pytest.fixture
def watchlist_client(tmp_path):
    db = sqlite3.connect(':memory:', check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.create_function('now', 0, lambda: datetime.now(timezone.utc).isoformat())
    db.execute('ATTACH DATABASE ? AS public', (str(tmp_path / 'watchlist.sqlite'),))
    db.executescript('''
        CREATE TABLE public.companies(company_id TEXT PRIMARY KEY, symbol TEXT UNIQUE,
            company_name TEXT, sector TEXT, exchange TEXT, is_active BOOLEAN);
        CREATE TABLE public.watchlists(user_id TEXT, company_id TEXT, pinned_at TEXT,
            PRIMARY KEY(user_id,company_id));
        INSERT INTO public.companies VALUES ('fpt','FPT','FPT','TECH','HOSE',1);
        INSERT INTO public.companies VALUES ('vcb','VCB','Vietcombank','BANK','HOSE',1);
    ''')
    owner = {'id': UUID(int=1)}
    app = FastAPI()
    app.include_router(watchlist.router)
    app.dependency_overrides[current_principal] = lambda: Principal(owner['id'], frozenset({'RESEARCHER'}))
    app.dependency_overrides[get_pool] = lambda: Pool(db)
    try:
        yield TestClient(app), owner, db
    finally:
        db.close()


def test_unfollowing_absent_vcb_preserves_fpt(watchlist_client):
    client, _, db = watchlist_client
    assert client.put('/api/watchlist/FPT').status_code == 204
    assert client.delete('/api/watchlist/VCB').status_code == 204
    assert [item['ticker'] for item in client.get('/api/watchlist').json()['items']] == ['FPT']
    assert db.execute('SELECT count(*) FROM public.watchlists').fetchone()[0] == 1


def test_two_users_have_independent_persistent_watchlists(watchlist_client):
    client, owner, db = watchlist_client
    assert client.put('/api/watchlist/FPT').status_code == 204
    owner['id'] = UUID(int=2)
    assert client.get('/api/watchlist').json()['items'] == []
    assert client.delete('/api/watchlist/FPT').status_code == 204
    assert client.put('/api/watchlist/VCB').status_code == 204
    assert [item['ticker'] for item in client.get('/api/watchlist').json()['items']] == ['VCB']
    owner['id'] = UUID(int=1)
    assert [item['ticker'] for item in client.get('/api/watchlist').json()['items']] == ['FPT']
    assert db.execute('SELECT count(*) FROM public.watchlists').fetchone()[0] == 2


def test_follow_twice_then_delete_preserves_unique_records(watchlist_client):
    client, _, db = watchlist_client
    for _ in range(2):
        assert client.put('/api/watchlist/FPT').status_code == 204
        assert [item['ticker'] for item in client.get('/api/watchlist').json()['items']] == ['FPT']
    assert db.execute('SELECT count(*) FROM public.watchlists').fetchone()[0] == 1
    assert client.delete('/api/watchlist/FPT').status_code == 204
    assert client.get('/api/watchlist').json()['items'] == []


def test_unknown_symbol_never_creates_orphan_record(watchlist_client):
    client, _, db = watchlist_client
    assert client.put('/api/watchlist/ZZZZZZZZZZ').status_code == 404
    assert client.get('/api/watchlist').json()['items'] == []
    assert db.execute('SELECT count(*) FROM public.watchlists').fetchone()[0] == 0
