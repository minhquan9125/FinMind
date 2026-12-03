from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_users
from src.auth import admin_users as store
from src.auth.authorization import Principal, current_principal


@pytest.fixture
def accounts(monkeypatch):
    app = FastAPI()
    app.include_router(admin_users.router)
    actor, target = uuid4(), uuid4()
    pool = object()
    monkeypatch.setattr(admin_users, 'get_pool', lambda: pool)
    app.dependency_overrides[current_principal] = lambda: Principal(actor, frozenset({'ADMINISTRATOR'}))
    return TestClient(app), app, pool, actor, target


def test_conversations_require_an_existing_account(accounts, monkeypatch):
    client, _, pool, _, target = accounts
    lookup = AsyncMock(side_effect=[None, {'user_id': target}])
    page = {'items': [], 'total': 0, 'offset': 3, 'limit': 5}
    read = AsyncMock(return_value=page)
    monkeypatch.setattr(store, 'get_user', lookup)
    monkeypatch.setattr(store, 'conversations', read)
    url = f'/api/v1/admin/users/{target}/conversations?offset=3&limit=5'
    assert client.get(url).status_code == 404
    read.assert_not_awaited()
    assert client.get(url).json() == page
    read.assert_awaited_once_with(pool, target, offset=3, limit=5)


@pytest.mark.parametrize(('code', 'expected'), [
    (None, 200), ('USER_NOT_FOUND', 404), ('ACTOR_NOT_ADMINISTRATOR', 403),
    ('USER_ACCESS_CHANGED', 409), ('LAST_ACTIVE_ADMIN_REQUIRED', 409),
    ('CANNOT_REMOVE_OWN_ADMIN_ACCESS', 409),
])
def test_access_update_preserves_authorization_and_store_conflicts(accounts, monkeypatch, code, expected):
    client, app, pool, actor, target = accounts
    stamp = datetime(2026, 12, 2, tzinfo=timezone.utc)
    result = {'user_id': str(target), 'is_active': False}
    update = AsyncMock(return_value=result, side_effect=store.UserAccessError(code) if code else None)
    monkeypatch.setattr(store, 'update_access', update)
    url = f'/api/v1/admin/users/{target}/access'
    payload = {'is_active': False, 'roles': ['RESEARCHER'], 'expected_updated_at': stamp.isoformat(), 'reason': '  Test access  '}

    app.dependency_overrides[current_principal] = lambda: Principal(actor, frozenset({'RESEARCHER'}))
    assert client.put(url, json=payload).status_code == 403
    update.assert_not_awaited()
    app.dependency_overrides[current_principal] = lambda: Principal(actor, frozenset({'ADMINISTRATOR'}))

    response = client.put(url, json=payload)
    assert response.status_code == expected
    assert response.json() == ({'detail': code} if code else result)
    update.assert_awaited_once_with(pool, target, actor, is_active=False, roles=['RESEARCHER'],
                                   expected_updated_at=stamp, reason='Test access')
