"""Expanded Sprint 3 QA tests: Auth edge cases, UC05 (BR-21 pre-Gemini budget + NFR04/ADR05 provider errors + trace postcondition), Search boundaries."""
import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
import pytest

from src.api.routers import auth as auth_router, search as search_router
from src.auth import repository as auth_repo
from src.auth.authorization import Principal, current_principal
from src.auth.rate_limiter import login_limiter
from src.auth.schemas import ForgotPasswordRequest, RegisterRequest, ResetPasswordRequest
from src.auth.service import create_access_token, create_password_reset_token, hash_password
from src.b1_answering.application.service import complete_retrieval
from src.b1_answering.core.policy import Budget, Limits
from src.b1_answering.providers.gemini import GeminiError
from src.core.config import get_settings
from src.documents import repository as doc_repo
from src.documents.api_budget import ApiBudget
from src.documents.embeddings import get_embedding_service
from src.documents.research_metrics import ObservedResearch, ResearchMetrics


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(auth_router.router)
    settings = get_settings().model_copy(
        update={
            "jwt_secret_key": SecretStr("qa-jwt-secret-key-at-least-32-chars-long"),
            "frontend_url": "http://127.0.0.1:5193",
            "auth_max_failed_attempts": 3,
            "auth_lockout_minutes": 5,
        }
    )
    monkeypatch.setattr(auth_router, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_router, "get_pool", object)
    login_limiter._states.clear()

    users_by_email = {}
    users_by_id = {}
    sessions = {}

    async def find_by_email(pool, email):
        return users_by_email.get(email)

    async def find_by_id(pool, uid):
        return users_by_id.get(uid)

    async def create_user(pool, email, full_name, password_hash, default_role_code="RESEARCHER"):
        if email in users_by_email:
            raise asyncpg.UniqueViolationError("dup")
        uid = uuid4()
        u = {
            "user_id": uid,
            "email": email,
            "full_name": full_name,
            "password_hash": password_hash,
            "roles": [default_role_code],
            "is_active": True,
            "created_at": "2026-12-03T10:00:00Z",
        }
        users_by_email[email] = u
        users_by_id[uid] = u
        return u

    async def get_roles(pool, uid):
        return users_by_id[uid]["roles"]

    async def create_session(pool, uid, thash, days):
        sessions[thash] = uid

    async def rotate_session(pool, old_hash, new_hash, days):
        uid = sessions.pop(old_hash, None)
        if uid is None:
            return None
        sessions[new_hash] = uid
        return users_by_id[uid]

    async def revoke_session(pool, thash):
        sessions.pop(thash, None)

    async def record_login(pool, uid):
        return None

    async def replace_pw(pool, uid, cur_hash, new_hash):
        u = users_by_id.get(uid)
        if not u or u["password_hash"] != cur_hash:
            return False
        u["password_hash"] = new_hash
        return True

    monkeypatch.setattr(auth_repo, "find_user_by_email", find_by_email)
    monkeypatch.setattr(auth_repo, "find_user_by_id", find_by_id)
    monkeypatch.setattr(auth_repo, "create_user", create_user)
    monkeypatch.setattr(auth_repo, "get_user_roles", get_roles)
    monkeypatch.setattr(auth_repo, "create_session", create_session)
    monkeypatch.setattr(auth_repo, "rotate_session", rotate_session)
    monkeypatch.setattr(auth_repo, "revoke_session", revoke_session)
    monkeypatch.setattr(auth_repo, "record_login", record_login)
    monkeypatch.setattr(auth_repo, "replace_password_if_current", replace_pw)
    monkeypatch.setattr(auth_router, "send_reset_email", lambda *a, **k: None)

    return TestClient(app), settings, users_by_email, users_by_id


def _reg_payload(**overrides):
    base = {
        "full_name": "Nguyen Van A",
        "email": "user@example.com",
        "password": "ValidPass!2026",
        "confirm_password": "ValidPass!2026",
        "accept_terms": True,
    }
    return {**base, **overrides}


# --- Auth Validation & Security (TC_S3_032..050) ---

def test_s3_032_register_rejects_weak_passwords():
    for weak in ("Short1!", "alllowercase1!", "ALLUPPERCASE1!", "NoDigitsHere!!", "NoSpecialChar1A"):
        with pytest.raises(ValidationError):
            RegisterRequest.model_validate(_reg_payload(password=weak, confirm_password=weak))


def test_s3_033_register_rejects_mismatched_confirm_password():
    with pytest.raises(ValidationError):
        RegisterRequest.model_validate(_reg_payload(confirm_password="OtherPass!2026"))


def test_s3_034_register_requires_accept_terms():
    with pytest.raises(ValidationError):
        RegisterRequest.model_validate(_reg_payload(accept_terms=False))


def test_s3_035_register_rejects_invalid_email_format():
    for bad in ("abc", "a@b", "user@", "@domain.com", "a b@example.com"):
        with pytest.raises(ValidationError):
            RegisterRequest.model_validate(_reg_payload(email=bad))


def test_s3_036_register_duplicate_case_insensitive_email_returns_409(auth_client):
    client, _, _, _ = auth_client
    r1 = client.post("/api/v1/auth/register", json=_reg_payload(email="User@Example.COM"))
    assert r1.status_code == 201
    r2 = client.post("/api/v1/auth/register", json=_reg_payload(email="user@example.com"))
    assert r2.status_code == 409


def test_s3_037_login_wrong_password_returns_401_without_user_enumeration(auth_client):
    client, _, _, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    r_bad_pw = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "Wrong!2026"})
    r_no_user = client.post("/api/v1/auth/login", json={"email": "missing@example.com", "password": "Wrong!2026"})
    assert r_bad_pw.status_code == 401 and r_no_user.status_code == 401
    assert r_bad_pw.json()["detail"] == r_no_user.json()["detail"]


def test_s3_038_login_rate_limiter_locks_after_repeated_failures(auth_client):
    client, _, _, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    for _ in range(2):
        assert client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "Wrong!2026"}).status_code == 401
    r3 = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "Wrong!2026"})
    assert r3.status_code == 429 and "Retry-After" in r3.headers


def test_s3_039_inactive_user_cannot_login(auth_client):
    client, _, users_by_email, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    users_by_email["user@example.com"]["is_active"] = False
    res = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "ValidPass!2026"})
    assert res.status_code == 401


def test_s3_040_refresh_rotates_token_and_rejects_reuse(auth_client):
    client, _, _, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    login = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "ValidPass!2026"}).json()["data"]
    rt1 = login["refresh_token"]
    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert ref.status_code == 200
    assert ref.json()["data"]["refresh_token"] != rt1
    reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert reuse.status_code == 401


def test_s3_041_logout_revokes_refresh_token(auth_client):
    client, _, _, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    rt = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "ValidPass!2026"}).json()["data"]["refresh_token"]
    assert client.post("/api/v1/auth/logout", json={"refresh_token": rt}).status_code == 204
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": rt}).status_code == 401


def test_s3_042_forgot_password_generic_202_for_unknown_email(auth_client):
    client, _, _, _ = auth_client
    res = client.post("/api/v1/auth/password/forgot", json={"email": "nobody@example.com"})
    assert res.status_code == 202 and res.json()["success"] is True


def test_s3_043_reset_password_invalid_or_reused_token_rejected(auth_client):
    client, settings, users_by_email, _ = auth_client
    client.post("/api/v1/auth/register", json=_reg_payload())
    u = users_by_email["user@example.com"]
    tok = create_password_reset_token(u["user_id"], u["password_hash"], settings)
    ok = client.post("/api/v1/auth/password/reset", json={
        "recovery_code": tok, "new_password": "NewPass!2026", "confirm_password": "NewPass!2026",
    })
    assert ok.status_code == 204
    reuse = client.post("/api/v1/auth/password/reset", json={
        "recovery_code": tok, "new_password": "OtherPass!2026", "confirm_password": "OtherPass!2026",
    })
    assert reuse.status_code == 400


def test_s3_044_google_login_invalid_credential_returns_401(auth_client, monkeypatch):
    client, _, _, _ = auth_client
    monkeypatch.setattr("src.api.routers.auth.id_token.verify_oauth2_token", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad token")))
    res = client.post("/api/v1/auth/google", json={"credential": "fake-google-id-token"})
    assert res.status_code == 401


def test_s3_045_tampered_jwt_rejected_with_401(monkeypatch):
    from src.api.routers import companies
    app = FastAPI()
    app.include_router(companies.router)
    client = TestClient(app)
    res = client.get("/api/companies", headers={"Authorization": "Bearer aaa.bbb.ccc"})
    assert res.status_code == 401


def test_s3_046_forgot_password_rejects_invalid_email_schema():
    with pytest.raises(ValidationError):
        ForgotPasswordRequest.model_validate({"email": "not-an-email"})


def test_s3_047_reset_password_rejects_short_recovery_code():
    with pytest.raises(ValidationError):
        ResetPasswordRequest.model_validate({"recovery_code": "short", "new_password": "ValidPass!2026", "confirm_password": "ValidPass!2026"})


# --- UC05 Deep Tests: Pre-Gemini Budget Gate (BR-21), Provider Errors (NFR04/ADR05), Trace Postcondition ---

def _ready_retrieval_result(scope_extra=None):
    from copy import deepcopy
    from src.documents.db_chunking import CHUNKER_VERSION
    from tests.test_live_research import pack
    ev = deepcopy(pack())
    ev["items"][0]["source_type"] = "BCTN"
    ev["items"][0]["locator"]["source_table"] = "annual_reports"
    ev["items"][0]["locator"]["doc_type"] = "ANNUAL_REPORT"
    ev["items"][0]["locator"]["reconstruction"]["chunker_version"] = CHUNKER_VERSION
    return {
        "status": "EVIDENCE_READY",
        "execution_mode": "LIVE",
        "retrieval_backend": "pgvector",
        "b1_decision": "VECTOR_RAG",
        "scope": {"source_type": "BCTN", "companies": ["FPT"], "periods": ["2026-Q2"], "metric_code": "CASH_AND_CASH_EQUIVALENTS", **(scope_extra or {})},
        "hybrid_router": {"route": "VECTOR", "tasks": [{"adapter": "dense_vector"}], "vector_calls": 1, "graph_calls": 0},
        "evidence_pack": ev,
    }


@pytest.mark.parametrize("period", ["day", "month"])
@pytest.mark.parametrize("mode", ["paid", "free", "unconfigured"])
@pytest.mark.parametrize("b3_enabled", [False, True], ids=["B1", "B3"])
def test_s3_048_uc05_br21_pre_gemini_daily_budget_exceeded_must_block_provider(
    tmp_path, monkeypatch, period, mode, b3_enabled,
):
    """Review v11.6 BR-21 oracle at the answering-service boundary, with valid retrieval."""
    from datetime import datetime, timezone
    from decimal import Decimal
    from src.api.routers import admin_ingestion
    from tests.test_b3_verification import Provider

    monkeypatch.setenv("ADMIN_STATE_BACKEND", "sqlite")
    at = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    metrics = ResearchMetrics(tmp_path)
    metrics.record(str(uuid4()), at.isoformat(), 40, {}, [{
        "model": "qa-model",
        "usage": {"input_tokens": 10000, "output_tokens": 10000, "total_tokens": 20000},
    }])
    budget_store = ApiBudget(tmp_path)
    monkeypatch.setattr(admin_ingestion, "get_settings", lambda: SimpleNamespace(admin_ingestion_directory=tmp_path))
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    client = TestClient(app)
    # Configure day first so the monthly variant also exercises a real CAS update.
    for configured_period in dict.fromkeys(["day", period]):
        response = client.put("/api/v1/admin/ingestion/budget", json={
            "mode": mode, "period": configured_period, "limit_usd": "0.001", "warn_at": 80,
            "rates": [{"model": "qa-model", "input_per_million": "10", "output_per_million": "10"}],
            "reason": "Review v11.6 BR-21 retest",
            "expected_version": client.get("/api/v1/admin/ingestion/budget").json()["version"],
        })
        assert response.status_code == 200, response.text
    usage = budget_store.snapshot(at)["usage"]
    assert usage["enforcement"] == "HARD_STOP"
    assert usage["period"] == period
    start = datetime.fromisoformat(usage["starts_at"])
    end = datetime.fromisoformat(usage["ends_at"])
    assert start <= at < end
    assert start.hour == end.hour == 0
    assert (end - start).days == (1 if period == "day" else 31)
    if period == "month":
        assert start.day == end.day == 1
    assert usage["exceeded"] is (mode == "paid")
    if mode == "paid":
        assert Decimal(usage["used_usd"]) == Decimal("0.20")

    class SpyProvider(Provider):
        def __init__(self):
            super().__init__()
            self.limits = Limits()
            self.count_tokens_calls = 0
            self.generate_calls = 0

        async def count_tokens(self, req):
            self.count_tokens_calls += 1
            return await super().count_tokens(req)

        async def generate(self, req):
            self.generate_calls += 1
            return await super().generate(req)

    provider = SpyProvider()
    budget = Budget(provider.limits, daily_budget_gate=lambda: budget_store.check_allowed(at))
    out = asyncio.run(complete_retrieval(
        "Tiền và tương đương tiền FPT quý 2/2026?", _ready_retrieval_result(), provider=provider,
        limits=provider.limits, budget=budget, b3_enabled=b3_enabled,
    ))
    answer = out["answering"]
    if mode == "paid":
        # B3 wraps policy errors in its system-failure response while retaining the reason code.
        assert answer["status"] == ("SYSTEM_UNAVAILABLE" if b3_enabled else "BUDGET_EXCEEDED")
        assert answer["reason_code"] == "DAILY_BUDGET_EXCEEDED"
        assert answer["draft"] is None
        assert provider.count_tokens_calls == provider.generate_calls == 0
    else:
        assert answer["status"] == "DRAFT_READY"
        expected_calls = 3 if b3_enabled else 1
        assert provider.count_tokens_calls == provider.generate_calls == expected_calls


@pytest.mark.parametrize("boundary", ["baseline", "context", "calls"])
def test_s3_049_uc05_per_request_budget_zero_calls_blocks_before_gemini(boundary):
    from tests.test_b3_verification import Provider

    limits = Limits(max_input_tokens=10) if boundary == "context" else Limits()
    budget = Budget(limits)
    if boundary == "calls":
        budget._calls_used = limits.max_generation_calls

    class SpyProvider(Provider):
        def __init__(self):
            super().__init__()
            self.limits = limits
            self.count_tokens_calls = self.generate_calls = 0

        async def count_tokens(self, req):
            self.count_tokens_calls += 1
            return 11 if boundary == "context" else 100

        async def generate(self, req):
            self.generate_calls += 1
            return await super().generate(req)

    provider = SpyProvider()
    out = asyncio.run(complete_retrieval(
        "Tiền và tương đương tiền FPT quý 2/2026?", _ready_retrieval_result(), provider=provider,
        limits=limits, budget=budget, b3_enabled=False,
    ))
    answer = out["answering"]
    assert answer["status"] == ("DRAFT_READY" if boundary == "baseline" else "BUDGET_EXCEEDED")
    assert provider.generate_calls == (1 if boundary == "baseline" else 0)
    assert provider.count_tokens_calls == (0 if boundary == "calls" else 1)
    if boundary == "context":
        assert answer["reason_code"] == "INPUT_LIMIT_EXCEEDED"
    if boundary != "baseline":
        assert answer["draft"] is None


def test_s3_050_uc05_nfr04_gemini_timeout_fails_closed_no_hallucination():
    limits = Limits.load()
    class TimeoutProvider:
        def __init__(self, lim): self.limits = lim
        async def count_tokens(self, req): raise TimeoutError()
        async def generate(self, req): raise TimeoutError()

    out = asyncio.run(complete_retrieval("Doanh thu FPT 2024?", _ready_retrieval_result(), provider=TimeoutProvider(limits), limits=limits))
    assert out["answering"]["status"] == "SYSTEM_UNAVAILABLE"
    assert out["answering"]["reason_code"] == "GEMINI_TIMEOUT"
    assert out["answering"]["draft"] is None


def test_s3_051_uc05_adr05_gemini_429_rate_limit_fails_closed():
    limits = Limits.load()
    class RateLimitProvider:
        def __init__(self, lim): self.limits = lim
        async def count_tokens(self, req): return 50
        async def generate(self, req): raise GeminiError("RATE_LIMITED")

    out = asyncio.run(complete_retrieval("Doanh thu FPT 2024?", _ready_retrieval_result(), provider=RateLimitProvider(limits), limits=limits))
    assert out["answering"]["status"] in ("SYSTEM_UNAVAILABLE", "BUDGET_EXCEEDED")
    assert out["answering"]["draft"] is None


def test_s3_052_uc05_adr05_gemini_503_unavailable_fails_closed():
    limits = Limits.load()
    class OutageProvider:
        def __init__(self, lim): self.limits = lim
        async def count_tokens(self, req): return 50
        async def generate(self, req): raise GeminiError("GEMINI_UNAVAILABLE")

    out = asyncio.run(complete_retrieval("Doanh thu FPT 2024?", _ready_retrieval_result(), provider=OutageProvider(limits), limits=limits))
    assert out["answering"]["status"] == "SYSTEM_UNAVAILABLE"
    assert out["answering"]["reason_code"] == "GEMINI_UNAVAILABLE"


def test_s3_053_uc05_adr05_gemini_malformed_json_response_fails_closed():
    limits = Limits.load()
    class BadJsonProvider:
        def __init__(self, lim): self.limits = lim
        async def count_tokens(self, req): return 50
        async def generate(self, req): raise GeminiError("INVALID_GEMINI_RESPONSE")

    out = asyncio.run(complete_retrieval("Doanh thu FPT 2024?", _ready_retrieval_result(), provider=BadJsonProvider(limits), limits=limits))
    assert out["answering"]["status"] == "SYSTEM_UNAVAILABLE"
    assert "AIza" not in (out["answering"].get("message") or "")


def test_s3_054_uc05_provider_not_configured_returns_system_unavailable():
    limits = Limits.load()
    out = asyncio.run(complete_retrieval("Doanh thu FPT 2024?", _ready_retrieval_result(), provider=None, limits=limits))
    assert out["answering"]["status"] == "SYSTEM_UNAVAILABLE"
    assert out["answering"]["reason_code"] == "PROVIDER_NOT_CONFIGURED"


def test_s3_055_uc05_postcondition_observed_research_records_trace_and_routing_plan(tmp_path):
    metrics = ResearchMetrics(tmp_path)
    class FakeEngine:
        async def answer(self, question, session_id):
            res = _ready_retrieval_result()
            res["answering"] = {
                "status": "DRAFT_READY",
                "reason_code": "OK",
                "citations": [{"source_id": "src-fpt-2024", "chunk_id": "chk-fpt-1", "source_type": "FINANCIAL_REPORT", "title": "BCTC", "source_url": "https://fpt.com.vn/a.pdf"}],
                "manifest": {"response_mode": "EXTRACTIVE", "config_version": "b1-v1", "components": {"b3_evidence_gate": False, "b3_answer_verification": False}},
                "trace": [{"event": "budget_snapshot"}],
            }
            return res

    obs = ObservedResearch(FakeEngine(), metrics, background=False)
    asyncio.run(obs.answer("Doanh thu FPT 2024?", "sess-1"))
    listed = metrics.list()
    assert listed["total"] == 1
    detail = metrics.detail(listed["items"][0]["id"])
    assert detail["details"]["path"] == "VECTOR_RAG"
    assert detail["details"]["router"]["route"] == "VECTOR"


def test_s3_056_uc05_postcondition_records_error_trace_on_exception(tmp_path):
    metrics = ResearchMetrics(tmp_path)
    class FailingEngine:
        async def answer(self, question, session_id):
            raise RuntimeError("Upstream provider crash")

    obs = ObservedResearch(FailingEngine(), metrics, background=False)
    with pytest.raises(RuntimeError):
        asyncio.run(obs.answer("FPT 2024?", "sess-err"))
    listed = metrics.list()
    assert listed["total"] == 1 and listed["items"][0]["outcome"] == "ERROR"


# --- Search & Filtered Search Boundaries (TC_S3_057..075) ---

@pytest.fixture
def search_client(monkeypatch):
    app = FastAPI()
    app.include_router(search_router.router)
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=7), frozenset({"RESEARCHER"}))
    class Embedder:
        def embed_query(self, q): return [0.5, 0.5]
    app.dependency_overrides[get_embedding_service] = Embedder
    monkeypatch.setattr(search_router, "get_pool", object)
    docs = {"d1": {"id": "d1", "filename": "fpt.pdf", "file_type": "PDF"}}
    async def get_doc(pool, did): return docs.get(did)
    async def vec(pool, did, idx, vec, top_k):
        return [{"chunk_index": 0, "page": 1, "text": "Doanh thu FPT 2024 tang 20%.", "score": 0.91}][:top_k]
    async def corp_idx(pool, cid): return None
    monkeypatch.setattr(doc_repo, "get_document", get_doc)
    monkeypatch.setattr(doc_repo, "vector_search", vec)
    monkeypatch.setattr(doc_repo, "get_corpus_index", corp_idx)
    return TestClient(app)


def test_s3_057_search_rejects_blank_query(search_client):
    res = search_client.post("/api/search", json={"document_id": "d1", "query": "   ", "top_k": 3})
    assert res.status_code == 400


def test_s3_058_search_missing_document_returns_404(search_client):
    res = search_client.post("/api/search", json={"document_id": "missing-doc", "query": "doanh thu", "top_k": 3})
    assert res.status_code == 404


def test_s3_059_search_respects_top_k_limit(search_client):
    res = search_client.post("/api/search", json={"document_id": "d1", "query": "doanh thu", "top_k": 1})
    assert res.status_code == 200 and len(res.json()["results"]) == 1


def test_s3_060_filtered_search_rejects_both_corpus_and_index(search_client):
    res = search_client.post("/api/search/filtered", json={
        "query": "FPT", "corpus_version_id": str(uuid4()), "index_version_id": "idx-1",
    })
    assert res.status_code == 400


def test_s3_061_filtered_search_rejects_preview_without_corpus(search_client):
    res = search_client.post("/api/search/filtered", json={"query": "FPT", "preview_source_changed": True})
    assert res.status_code == 400


def test_s3_062_filtered_search_unknown_corpus_returns_404(search_client):
    res = search_client.post("/api/search/filtered", json={"query": "FPT", "corpus_version_id": str(uuid4())})
    assert res.status_code == 404


def test_s3_063_filtered_search_rejects_top_k_out_of_range(search_client):
    assert search_client.post("/api/search/filtered", json={"query": "FPT", "top_k": 0}).status_code == 422
    assert search_client.post("/api/search/filtered", json={"query": "FPT", "top_k": 21}).status_code == 422


def test_s3_064_filtered_search_rejects_empty_query(search_client):
    assert search_client.post("/api/search/filtered", json={"query": ""}).status_code == 422


def test_s3_065_price_search_rejects_whitespace_question(search_client):
    assert search_client.post("/api/search/price", json={"question": "   "}).status_code == 400


def test_s3_066_price_search_validates_symbol_length(search_client):
    assert search_client.post("/api/search/price", json={"question": "gia FPT", "company_symbol": "A" * 17}).status_code == 422


def test_s3_067_search_unauthenticated_returns_401():
    app = FastAPI()
    app.include_router(search_router.router)
    client = TestClient(app)
    assert client.post("/api/search", json={"document_id": "d1", "query": "FPT"}).status_code == 401
    assert client.post("/api/search/filtered", json={"query": "FPT"}).status_code == 401
    assert client.post("/api/search/price", json={"question": "gia FPT"}).status_code == 401


def test_s3_068_text_analysis_tokenizer_handles_vietnamese_diacritics():
    from src.documents.text_analysis import tokenize
    toks = tokenize("Lợi nhuận sau thuế FPT năm 2024 đạt 7.849 tỷ!")
    assert "fpt" in toks and "2024" in toks


def test_s3_069_text_analysis_removes_stopwords_gracefully():
    from src.documents.text_analysis import tokenize_with_trace
    traced = tokenize_with_trace("của và là doanh_thu")
    assert any(not t.kept for t in traced)


def test_s3_070_uc05_router_metrics_trace_detail_404_on_unknown(tmp_path, monkeypatch):
    from src.api.routers import admin_ingestion
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path)
    monkeypatch.setattr(admin_ingestion, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    client = TestClient(app)
    assert client.get(f"/api/v1/admin/ingestion/traces/{uuid4()}").status_code == 404


def test_s3_071_uc05_traces_filter_by_company_and_outcome(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from src.api.routers import admin_ingestion
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path)
    monkeypatch.setattr(admin_ingestion, "get_settings", lambda: settings)
    m = ResearchMetrics(tmp_path)
    ts = datetime.now(timezone.utc).isoformat()
    m.record(str(uuid4()), ts, 20, {"scope": {"companies": ["FPT"]}, "answering": {"status": "DRAFT_READY"}}, [])
    m.record(str(uuid4()), ts, 20, {"scope": {"companies": ["VCB"]}, "status": "SYSTEM_UNAVAILABLE"}, [], failed=True)
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    client = TestClient(app)
    res = client.get("/api/v1/admin/ingestion/traces?company=FPT&outcome=SUCCESS")
    assert res.status_code == 200 and res.json()["total"] == 1


def test_s3_072_uc05_traces_rejects_lowercase_company_filter(tmp_path, monkeypatch):
    from src.api.routers import admin_ingestion
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path)
    monkeypatch.setattr(admin_ingestion, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), frozenset({"ADMINISTRATOR"}))
    assert TestClient(app).get("/api/v1/admin/ingestion/traces?company=fpt!").status_code == 422


def test_s3_073_uc05_traces_never_persist_api_key_in_details(tmp_path):
    from datetime import datetime, timezone
    m = ResearchMetrics(tmp_path)
    rid = str(uuid4())
    m.record(rid, datetime.now(timezone.utc).isoformat(), 30, {"scope": {"companies": ["FPT"]}}, [], question="Doanh thu FPT?")
    raw = json.dumps(m.detail(rid))
    assert "AIza" not in raw and "prompt" not in raw


def test_s3_074_search_price_rejects_empty_question_pydantic():
    with pytest.raises(ValidationError):
        from src.documents.schemas import PriceQueryRequest
        PriceQueryRequest.model_validate({"question": ""})


def test_s3_075_search_sqli_payload_does_not_crash(search_client):
    res = search_client.post("/api/search", json={"document_id": "d1", "query": "FPT' OR '1'='1'; DROP TABLE users;--", "top_k": 2})
    assert res.status_code == 200 and len(res.json()["results"]) >= 1
