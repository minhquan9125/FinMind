"""Exercise the real Admin role dependency before any mutating handler runs."""
from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from src.api.routers import admin_ingestion as api
from src.auth.authorization import Principal, current_principal
from src.documents.admin_ingestion import Queue

BASE = '/api/v1/admin/ingestion'


@pytest.fixture
def admin_client(tmp_path, monkeypatch):
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path,
                               gemini_keys_secret=SecretStr('qa-encryption-key-with-more-than-32-characters'),
                               gemini_api_key=SecretStr(''), gemini_api_keys=SecretStr(''),
                               research_corpus_version_id=str(UUID(int=21)), admin_ingest_database_url=None)
    monkeypatch.setattr(api, 'get_settings', lambda: settings)
    app = FastAPI()
    app.include_router(api.router)
    principal = {'roles': frozenset({'RESEARCHER'})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), principal['roles'])
    return TestClient(app), principal, Queue(tmp_path)


def test_researcher_admin_rejection_and_admin_access(admin_client):
    client, principal, _ = admin_client
    assert client.get(BASE + '/source').status_code == 403
    principal['roles'] = frozenset({'ADMINISTRATOR'})
    assert client.get(BASE + '/source').status_code == 200


def test_researcher_cannot_read_gemini_keys(admin_client):
    client, _, _ = admin_client
    response = client.get(BASE + '/gemini-keys')
    assert response.status_code == 403
    assert set(response.json()) == {'detail'}


def test_researcher_cannot_move_serving_corpus(admin_client):
    client, _, queue = admin_client
    before = queue.serving_corpus(str(UUID(int=21)))
    response = client.post(BASE + f'/corpus/{UUID(int=22)}/serve')
    assert response.status_code == 403
    assert queue.serving_corpus(str(UUID(int=21))) == before


def test_researcher_cannot_read_audit(admin_client):
    client, _, _ = admin_client
    response = client.get(BASE + '/audit')
    assert response.status_code == 403
    assert set(response.json()) == {'detail'}


def test_researcher_source_and_budget_writes_leave_config_unchanged(admin_client):
    client, principal, queue = admin_client
    principal['roles'] = frozenset({'ADMINISTRATOR'})
    before_source = client.get(BASE + '/source').json()
    before_budget = client.get(BASE + '/budget').json()
    principal['roles'] = frozenset({'RESEARCHER'})
    assert client.put(BASE + '/source', json={'enabled': True, 'hour': 1, 'limit': 1}).status_code == 403
    assert client.put(BASE + '/budget', json={'mode': 'paid', 'limit_usd': '1'}).status_code == 403
    principal['roles'] = frozenset({'ADMINISTRATOR'})
    assert client.get(BASE + '/source').json() == before_source
    assert client.get(BASE + '/budget').json() == before_budget
