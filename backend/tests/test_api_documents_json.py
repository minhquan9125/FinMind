"""API-level smoke tests for the JSON-based document endpoints
(POST /api/documents/json and POST /api/documents/import-symbol/{symbol}).

Same approach as test_api_search.py: fake embedder + monkeypatched
repository.* so no real database or BAAI/bge-m3 model is required.
"""

from contextlib import asynccontextmanager
import io
import json
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient

from src.documents import repository
from src.core.config import Settings, get_settings
from src.documents.embeddings import get_embedding_service
from src.main import app
from src.auth.authorization import Principal, current_principal


class FakeEmbedder:
    def embed_texts(self, texts):
        return [[0.1] * 4 for _ in texts]

    def embed_query(self, text):
        return [0.1] * 4


app.dependency_overrides[get_embedding_service] = lambda: FakeEmbedder()
client = TestClient(app)


@pytest.fixture(autouse=True)
def authorized_engineer():
    app.dependency_overrides[current_principal] = lambda: Principal(uuid4(), frozenset({"DATA_ENGINEER"}))
    yield
    app.dependency_overrides.pop(current_principal, None)


def _patch_storage(monkeypatch):
    async def fake_ensure_index_version(pool, chunk_size, chunk_overlap, embedding_model):
        return "index-1"

    async def fake_create_document(pool, filename, page_count, file_type, file_size, sha256, doc_type):
        return "doc-1"

    async def fake_insert_chunks(pool, document_id, index_version_id, rows):
        fake_insert_chunks.rows = rows

    async def fake_store_source(*args): return 'source-1'
    monkeypatch.setattr('src.documents.upload_source.store_upload_source', fake_store_source)
    monkeypatch.setattr(repository, "ensure_index_version", fake_ensure_index_version)
    monkeypatch.setattr(repository, "create_document", fake_create_document)
    monkeypatch.setattr(repository, "insert_chunks", fake_insert_chunks)
    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self

        @asynccontextmanager
        async def transaction(self):
            yield

    monkeypatch.setattr("src.api.routers.documents.get_pool", Pool)
    return fake_insert_chunks


def test_upload_json_document_normalized_financial_payload(monkeypatch):
    _patch_storage(monkeypatch)
    payload = {
        "symbol": "SSI",
        "price_history": [
            {"date": "2024-01-02", "open": 30.0, "high": 31.0, "low": 29.5, "close": 30.5, "volume": 1000},
        ],
        "financial_data": {
            "ratios": [{"period_label": "2024-Q1", "period_type": "QUARTER", "pe": 11.5}],
            "income_statement": [],
            "balance_sheet": [],
            "cash_flow_statement": [],
        },
    }
    files = {"file": ("SSI.json", io.BytesIO(json.dumps(payload).encode("utf-8")), "application/json")}
    response = client.post("/api/documents/json", files=files)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "doc-1"
    assert body["chunk_count"] >= 1


def test_chunk_write_failure_rolls_back_document_and_source(monkeypatch):
    from src.documents import upload_source

    durable = []

    class Connection:
        def __init__(self):
            self.pending = None

        @asynccontextmanager
        async def transaction(self):
            self.pending = []
            try:
                yield
            except Exception:
                self.pending.clear()
                raise
            else:
                durable.extend(self.pending)
            finally:
                self.pending = None

    connection = Connection()

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield connection

    def write(label):
        async def insert(target, *args):
            assert target is connection and target.pending is not None
            target.pending.append(label)
            return label

        return insert

    async def fail_chunks(target, document_id, index_id, rows):
        assert target is connection
        assert target.pending == ['index', 'document', 'source']
        raise RuntimeError('simulated chunk write failure')

    monkeypatch.setattr('src.api.routers.documents.get_pool', Pool)
    monkeypatch.setattr(repository, 'ensure_index_version', write('index'))
    monkeypatch.setattr(repository, 'create_document', write('document'))
    monkeypatch.setattr(upload_source, 'store_upload_source', write('source'))
    monkeypatch.setattr(repository, 'insert_chunks', fail_chunks)

    with pytest.raises(RuntimeError, match='simulated chunk write failure'):
        client.post('/api/documents/json', files={'file': ('data.json', b'[{"name":"FPT"}]', 'application/json')})
    assert durable == []


def test_upload_json_document_generic_list_payload(monkeypatch):
    _patch_storage(monkeypatch)
    payload = [{"name": "a", "value": 1}, {"name": "b", "value": 2}]
    files = {"file": ("rows.json", io.BytesIO(json.dumps(payload).encode("utf-8")), "application/json")}
    response = client.post("/api/documents/json", files=files)
    assert response.status_code == 200
    assert response.json()["chunk_count"] == 2


def test_upload_json_document_rejects_invalid_json(monkeypatch):
    _patch_storage(monkeypatch)
    files = {"file": ("bad.json", io.BytesIO(b"{not valid json"), "application/json")}
    response = client.post("/api/documents/json", files=files)
    assert response.status_code == 400


def test_upload_json_document_rejects_non_json_filename(monkeypatch):
    _patch_storage(monkeypatch)
    files = {"file": ("doc.txt", io.BytesIO(b"hello"), "text/plain")}
    response = client.post("/api/documents/json", files=files)
    assert response.status_code == 400


def test_import_symbol_reads_normalized_file(tmp_path, monkeypatch):
    _patch_storage(monkeypatch)
    payload = {
        "symbol": "SSI",
        "price_history": [
            {"date": "2024-01-02", "open": 30.0, "high": 31.0, "low": 29.5, "close": 30.5, "volume": 1000},
        ],
        "financial_data": {"ratios": [{"period_label": "2024-Q1", "period_type": "QUARTER", "pe": 11.5}]},
    }
    (tmp_path / "SSI.json").write_text(json.dumps(payload), encoding="utf-8")

    fake_settings = Settings(financial_data_dir=str(tmp_path))
    app.dependency_overrides[get_settings] = lambda: fake_settings
    try:
        response = client.post("/api/documents/import-symbol/ssi")
    finally:
        del app.dependency_overrides[get_settings]

    assert response.status_code == 200
    assert response.json()["filename"] == "SSI.json"


def test_import_symbol_404_when_file_missing(tmp_path, monkeypatch):
    _patch_storage(monkeypatch)
    fake_settings = Settings(financial_data_dir=str(tmp_path))
    app.dependency_overrides[get_settings] = lambda: fake_settings
    try:
        response = client.post("/api/documents/import-symbol/ZZZ")
    finally:
        del app.dependency_overrides[get_settings]

    assert response.status_code == 404
