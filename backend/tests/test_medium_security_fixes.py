"""Regression tests for Medium-priority security and operational fixes."""
from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_ingestion as admin_api
from src.api.routers import documents as docs_api
from src.api.routers import hybrid_router as router_api
from src.auth import revocation
from src.auth.authorization import Principal, current_principal
from src.auth.rate_limiter import auth_endpoint_limiter, login_limiter
from src.auth.service import create_refresh_token, hash_refresh_token
from src.core.config import Settings, get_settings
from src.documents.admin_corpus import CorpusActionError, switch_serving
from src.documents.admin_ingestion import Queue
from src.documents.chunking import extract_pages
from src.documents.schemas import SearchRequest
from src.main import app


client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_limiters():
    saved_overrides = dict(app.dependency_overrides)
    login_limiter.reset()
    revocation.reset()
    yield
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved_overrides)
    login_limiter.reset()
    revocation.reset()


# --- 1. Path traversal & upload size/depth/header guards ---

def test_import_symbol_blocks_backslash_traversal_and_hides_disk_path(tmp_path):
    (tmp_path.parent / "SECRET_OUTSIDE.json").write_text('{"secret": 1}', encoding="utf-8")
    fake_settings = Settings(_env_file=None, jwt_secret_key="x" * 40, financial_data_dir=str(tmp_path))

    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    app.dependency_overrides[get_settings] = lambda: fake_settings
    app.dependency_overrides[docs_api.get_embedding_service] = lambda: SimpleNamespace(embed_texts=lambda xs: [[0.0]] * len(xs))
    try:
        for bad in (r"..\\SECRET_OUTSIDE", "FPT..\\", "FPT$BAD", "ABCDEFGHIJK"):
            res = client.post(f"/api/documents/import-symbol/{bad}")
            assert res.status_code in (400, 404), (bad, res.status_code)
            assert str(tmp_path) not in res.text
        missing = client.post("/api/documents/import-symbol/ZZZ")
        assert missing.status_code == 404
        assert str(tmp_path) not in missing.text
    finally:
        app.dependency_overrides.pop(current_principal, None)
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(docs_api.get_embedding_service, None)
        (tmp_path.parent / "SECRET_OUTSIDE.json").unlink(missing_ok=True)


def test_document_upload_rejects_oversized_spoofed_pdf_and_deep_json(monkeypatch):
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    app.dependency_overrides[docs_api.get_embedding_service] = lambda: SimpleNamespace(embed_texts=lambda xs: [[0.0]] * len(xs))
    try:
        # Spoofed PDF content-type without %PDF- magic header -> 400
        res_spoof = client.post(
            "/api/documents",
            files={"file": ("fake.pdf", io.BytesIO(b"not a real pdf"), "application/pdf")},
        )
        assert res_spoof.status_code == 400

        # Oversized upload (> limit) -> 413
        monkeypatch.setattr(docs_api, "MAX_UPLOAD_BYTES", 1024)
        res_big = client.post(
            "/api/documents/json",
            files={"file": ("huge.json", io.BytesIO(b"[" + b"1," * 1000 + b"1]"), "application/json")},
        )
        assert res_big.status_code == 413

        # Deeply nested JSON (> 32 levels) -> 400
        monkeypatch.setattr(docs_api, "MAX_UPLOAD_BYTES", 25 * 1024 * 1024)
        nested: object = 1
        for _ in range(40):
            nested = [nested]
        res_deep = client.post(
            "/api/documents/json",
            files={"file": ("deep.json", io.BytesIO(json.dumps(nested).encode()), "application/json")},
        )
        assert res_deep.status_code == 400
    finally:
        app.dependency_overrides.pop(current_principal, None)
        app.dependency_overrides.pop(docs_api.get_embedding_service, None)


# --- 2. SearchRequest & RouterTestRequest upper bounds ---

def test_search_and_router_requests_enforce_upper_bounds():
    with pytest.raises(Exception):
        SearchRequest(document_id="doc-1", query="x" * 4001)
    with pytest.raises(Exception):
        SearchRequest(document_id="doc-1", query="revenue", top_k=51)
    with pytest.raises(Exception):
        SearchRequest(document_id="doc-1", query="revenue", top_k=0)
    ok = SearchRequest(document_id="doc-1", query="revenue", top_k=10)
    assert ok.top_k == 10

    with pytest.raises(Exception):
        router_api.RouterTestRequest(question="q" * 4001)


# --- 3. Auth rate limiting & refresh-token reuse session revocation ---

def test_forgot_password_throttles_email_and_ip(monkeypatch):
    sent = []
    uid = uuid4()
    monkeypatch.setattr("src.api.routers.auth.get_pool", lambda: object())
    monkeypatch.setattr(
        "src.auth.repository.find_user_by_email",
        lambda pool, email: asyncio.sleep(
            0, result={"user_id": uid, "email": email, "password_hash": "$argon2id$x", "is_active": True}
        ),
    )
    monkeypatch.setattr("src.api.routers.auth.send_reset_email", lambda email, url: sent.append((email, url)))

    # Per-email silent cap: at most 3 emails sent per 15m even after 5 requests, still 202
    for _ in range(5):
        r = client.post("/api/v1/auth/password/forgot", json={"email": "target@finmind.vn"})
        assert r.status_code == 202
    assert len(sent) == 3

    # Per-IP hard cap: >10 requests from same IP -> 429
    hit_429 = False
    for i in range(8):
        r = client.post("/api/v1/auth/password/forgot", json={"email": f"u{i}@finmind.vn"})
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429 is True


def test_replaying_rotated_refresh_token_revokes_compromised_session(monkeypatch):
    user_id = uuid4()
    session_id = uuid4()
    active_hashes = set()
    revoked_sids = []

    raw, digest = create_refresh_token()
    active_hashes.add(digest)

    class FakePool:
        async def execute(self, *args):
            return "UPDATE 1"

    monkeypatch.setattr("src.api.routers.auth.get_pool", lambda: FakePool())

    async def fake_rotate(pool, old_hash, new_hash, days):
        if old_hash not in active_hashes:
            return None
        active_hashes.remove(old_hash)
        active_hashes.add(new_hash)
        return {"session_id": session_id, "user_id": user_id, "email": "u@finmind.vn", "full_name": "U"}

    async def fake_roles(pool, uid):
        return ["RESEARCHER"]

    async def fake_revoke_by_id(pool, sid):
        revoked_sids.append(sid)
        active_hashes.clear()
        return True

    monkeypatch.setattr("src.auth.repository.rotate_session", fake_rotate)
    monkeypatch.setattr("src.auth.repository.get_user_roles", fake_roles)
    monkeypatch.setattr("src.auth.repository.revoke_session_by_id", fake_revoke_by_id)

    first = client.post("/api/v1/auth/refresh", json={"refresh_token": raw})
    assert first.status_code == 200
    assert hash_refresh_token(first.json()["data"]["refresh_token"]) in active_hashes

    # Replaying the already-rotated `raw` token revokes the entire session immediately!
    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": raw})
    assert replay.status_code == 401
    assert revoked_sids == [session_id]
    assert revocation.is_revoked(session_id=session_id) is True


# --- 4. Atomic corpus switch & DATA_ENGINEER overview budget scoping ---

def test_switch_serving_detects_concurrent_pointer_change(tmp_path):
    old_id = "00000000-0000-0000-0000-000000000001"
    new_id = "00000000-0000-0000-0000-000000000002"
    other_id = "00000000-0000-0000-0000-000000000003"
    idx_id = "00000000-0000-0000-0000-000000000010"

    q = Queue(tmp_path)
    q.publish_corpus(old_id, idx_id)
    assert q.publish_corpus(new_id, idx_id, expected_previous=other_id, default_corpus=old_id) is False
    assert q.serving_corpus(old_id) == old_id
    assert q.publish_corpus(new_id, idx_id, expected_previous=old_id, default_corpus=old_id) is True
    assert q.serving_corpus(old_id) == new_id


def test_overview_hides_api_budget_details_from_data_engineer(tmp_path, monkeypatch):
    fake_settings = SimpleNamespace(
        admin_ingestion_directory=tmp_path,
        research_corpus_version_id="00000000-0000-0000-0000-000000000001",
    )
    monkeypatch.setattr(admin_api, "get_settings", lambda: fake_settings)
    local_app = FastAPI()
    local_app.include_router(admin_api.router)
    with TestClient(local_app) as c:
        local_app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=2), frozenset({"DATA_ENGINEER"}))
        de_view = c.get("/api/v1/admin/ingestion/overview")
        assert de_view.status_code == 200
        assert de_view.json()["api_budget"] == {"status": "restricted"}

        local_app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
        adm_view = c.get("/api/v1/admin/ingestion/overview")
        assert adm_view.status_code == 200
        assert "usage" in adm_view.json()["api_budget"]
