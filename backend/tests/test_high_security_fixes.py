"""Regression tests for the 6 High-priority security and consistency fixes."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.auth import repository as auth_repo
from src.b1_answering.core.policy import Budget, Limits
from src.b1_answering.providers.failover import FailoverProvider, generate_budgeted
from src.b1_answering.providers.gemini import GeminiError
from src.documents.api_budget import ApiBudget, CachedBudgetGate
from src.documents.research_metrics import ResearchMetrics
from src.main import app
from src.retrieval_orchestration import chat_logic, live_research
from src.retrieval_orchestration.chat_rate_limiter import ChatRateLimitError, ChatUserLimiter
from src.retrieval_orchestration.conditional_assessment import attach_assessment
from src.retrieval_orchestration.postgres_sessions import PostgresSessionStore
from src.retrieval_orchestration.retrieval_flow.history import VIETNAM


client = TestClient(app)


# --- High #1 & #2: Google login audience, issuer, email_verified, and password-account collision ---

def test_google_login_rejects_when_client_id_unconfigured(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.setattr("src.api.routers.auth.get_settings", lambda: SimpleNamespace(google_client_id=""))
    seen_audiences = []

    # 1. Invalid token still returns 401 when real verifier rejects it (never audience=None)
    res_invalid = client.post("/api/v1/auth/google", json={"credential": "INVALID"})
    assert res_invalid.status_code == 401

    # 2. Even if verifier mock returns claims, missing GOOGLE_CLIENT_ID blocks login with 503
    def capture_audience(cred, req, audience, **kwargs):
        seen_audiences.append(audience)
        return {"email": "u@finmind.vn", "email_verified": True, "iss": "https://accounts.google.com"}

    monkeypatch.setattr("src.api.routers.auth.id_token.verify_oauth2_token", capture_audience)
    res = client.post("/api/v1/auth/google", json={"credential": "any-token"})
    assert res.status_code == 503
    assert seen_audiences == ["__UNCONFIGURED_GOOGLE_CLIENT_ID__"]


def test_google_login_requires_verified_email_and_valid_issuer(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "finmind-client.apps.googleusercontent.com")
    monkeypatch.setattr("src.api.routers.auth.get_pool", lambda: object())

    # Unverified email -> 401
    monkeypatch.setattr(
        "src.api.routers.auth.id_token.verify_oauth2_token",
        lambda *a, **kw: {
            "email": "victim@finmind.vn",
            "email_verified": False,
            "iss": "https://accounts.google.com",
            "name": "Unverified",
        },
    )
    res_unverified = client.post("/api/v1/auth/google", json={"credential": "tok-1"})
    assert res_unverified.status_code == 401

    # Invalid issuer -> 401
    monkeypatch.setattr(
        "src.api.routers.auth.id_token.verify_oauth2_token",
        lambda *a, **kw: {
            "email": "victim@finmind.vn",
            "email_verified": True,
            "iss": "https://evil.example.com",
            "name": "Bad Iss",
        },
    )
    res_bad_iss = client.post("/api/v1/auth/google", json={"credential": "tok-2"})
    assert res_bad_iss.status_code == 401

    # Exception message must not leak internal details
    def raise_internal(*a, **kw):
        raise ValueError("secret-internal-token-detail-xyz")

    monkeypatch.setattr("src.api.routers.auth.id_token.verify_oauth2_token", raise_internal)
    res_exc = client.post("/api/v1/auth/google", json={"credential": "tok-3"})
    assert res_exc.status_code == 401
    assert "secret-internal-token-detail-xyz" not in res_exc.text


def test_google_login_blocks_auto_merge_into_password_account(monkeypatch):
    class FakeTx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeConn:
        def __init__(self, row):
            self.row = row

        def transaction(self):
            return FakeTx()

        async def fetchrow(self, query, *args):
            assert "lower(email) = lower($1)" in query
            return self.row

    class FakeAcquire:
        def __init__(self, conn):
            self.conn = conn

        async def __aenter__(self):
            return self.conn

        async def __aexit__(self, *args):
            return False

    class FakePool:
        def __init__(self, row):
            self.conn = FakeConn(row)

        def acquire(self):
            return FakeAcquire(self.conn)

    # Existing password account -> raises PasswordAccountExistsError -> HTTP 409
    pw_row = {
        "user_id": uuid4(),
        "email": "admin@finmind.vn",
        "full_name": "Admin",
        "password_hash": "$argon2id$v=19$...",
        "is_active": True,
    }
    with pytest.raises(auth_repo.PasswordAccountExistsError):
        asyncio.run(auth_repo.get_or_create_google_user(FakePool(pw_row), "ADMIN@FINMIND.VN", "Admin"))

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "finmind-client.apps.googleusercontent.com")
    monkeypatch.setattr("src.api.routers.auth.get_pool", lambda: FakePool(pw_row))
    monkeypatch.setattr(
        "src.api.routers.auth.id_token.verify_oauth2_token",
        lambda *a, **kw: {
            "email": "ADMIN@FINMIND.VN",
            "email_verified": True,
            "iss": "accounts.google.com",
            "name": "Admin",
        },
    )
    res = client.post("/api/v1/auth/google", json={"credential": "tok-ok"})
    assert res.status_code == 409

    # Existing Google-only account (password_hash=None) still logs in
    google_row = {**pw_row, "password_hash": None}
    found = asyncio.run(auth_repo.get_or_create_google_user(FakePool(google_row), "Admin@FinMind.vn", "Admin"))
    assert found["email"] == "admin@finmind.vn"
    assert "password_hash" not in found


# --- High #3: Fail-closed budget gate & paid fallback enforcement ---

def test_cached_budget_gate_fails_closed_on_storage_error(tmp_path, monkeypatch):
    gate = CachedBudgetGate(tmp_path)

    def broken_check(self, at=None):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(ApiBudget, "check_allowed", broken_check)
    allowed, info = gate()
    assert allowed is False
    assert info["status"] == "unavailable"
    assert gate.can_use_paid_model("gpt-6.1-terra") is False


def test_paid_fallback_model_is_capped_in_free_mode_and_blocked_when_unconfigured(tmp_path):
    budget_store = ApiBudget(tmp_path)
    gate = CachedBudgetGate(tmp_path)

    # Default unconfigured mode: Gemini allowed, but paid OpenAI fallback blocked
    assert gate()[0] is True
    assert gate.can_use_paid_model("gpt-6.1-terra") is False

    # Free mode WITH rate for gpt-6.1-terra: allowed while under limit, HARD_STOP once exceeded
    v1 = budget_store.save(
        {
            "mode": "free",
            "period": "day",
            "limit_usd": "0.000010",
            "warn_at": 80,
            "rates": [{"model": "gpt-6.1-terra", "input_per_million": "1", "output_per_million": "2"}],
        },
        "admin",
        "free gemini + capped openai fallback",
        None,
    )
    assert gate.can_use_paid_model("gpt-6.1-terra") is True

    metrics = ResearchMetrics(tmp_path)
    metrics.record(
        str(uuid4()),
        datetime.now(timezone.utc).isoformat(),
        100,
        {"scope": {"companies": ["FPT"]}, "answering": {"status": "DRAFT_READY", "reason_code": "SUCCESS"}},
        [{"model": "gpt-6.1-terra", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}],
    )
    snap = budget_store.snapshot()
    assert Decimal(snap["usage"]["used_usd"]) == Decimal("0.000020")
    assert snap["usage"]["exceeded"] is True
    assert gate()[0] is False
    assert gate.can_use_paid_model("gpt-6.1-terra") is False


def test_failover_provider_skips_openai_when_fallback_disallowed_by_budget():
    class FakePrimary:
        limits = Limits()

        async def count_tokens(self, req):
            return 10

        async def generate(self, req):
            raise GeminiError("GEMINI_UNAVAILABLE")

    class FakeFallback:
        limits = Limits()
        calls = 0

        def available(self):
            return True

        async def count_tokens(self, req):
            return 10

        async def generate(self, req):
            self.calls += 1
            return {"payload": {"claims": []}, "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}}

    fb = FakeFallback()
    provider = FailoverProvider(FakePrimary(), fb, fallback_allowed=lambda: False)
    with pytest.raises(GeminiError, match="GEMINI_UNAVAILABLE"):
        asyncio.run(generate_budgeted(provider, {}, Budget(Limits()), []))
    assert fb.calls == 0


# --- High #4: Per-user chat rate, concurrency, and session caps ---

def test_chat_user_limiter_enforces_concurrency_minute_daily_and_session_caps():
    limiter = ChatUserLimiter()
    owner = str(uuid4())

    # Concurrency cap
    with limiter.turn_slot(owner, max_concurrent=1, max_per_minute=10, max_per_day=20):
        with pytest.raises(ChatRateLimitError) as exc:
            with limiter.turn_slot(owner, max_concurrent=1, max_per_minute=10, max_per_day=20):
                pass
        assert exc.value.status == 429 and exc.value.retry_after >= 1

    # Minute burst cap
    limiter.reset()
    for _ in range(2):
        with limiter.turn_slot(owner, max_concurrent=3, max_per_minute=2, max_per_day=20):
            pass
    with pytest.raises(ChatRateLimitError):
        with limiter.turn_slot(owner, max_concurrent=3, max_per_minute=2, max_per_day=20):
            pass

    # Daily cap
    limiter.reset()
    for _ in range(2):
        with limiter.turn_slot(owner, max_concurrent=3, max_per_minute=10, max_per_day=2):
            pass
    with pytest.raises(ChatRateLimitError):
        with limiter.turn_slot(owner, max_concurrent=3, max_per_minute=10, max_per_day=2):
            pass

    # Session count cap in PostgresSessionStore
    class MemRepo:
        def __init__(self):
            self.items = []

        async def list(self, uid):
            return [d for d in self.items if d["owner"] == uid]

        async def create(self, uid, doc):
            self.items.append(doc)

    store = PostgresSessionStore(repository=MemRepo(), max_sessions=2)
    asyncio.run(store.create(owner))
    asyncio.run(store.create(owner))
    with pytest.raises( Exception ) as cap_exc:
        asyncio.run(store.create(owner))
    assert getattr(cap_exc.value, "status", None) == 429


# --- High #5: Vietnam timezone used for "today" between 00:00 and 07:00 VN ---

def test_append_turn_passes_vietnam_today_not_utc_yesterday(monkeypatch):
    # 2026-12-03 18:30 UTC == 2026-12-04 01:30 Asia/Ho_Chi_Minh
    fixed_utc = datetime(2026, 12, 3, 18, 30, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_utc.astimezone(tz) if tz is not None else fixed_utc.replace(tzinfo=None)

    monkeypatch.setattr(chat_logic, "datetime", FixedDateTime)
    monkeypatch.setattr(live_research, "datetime", FixedDateTime)
    assert live_research._vn_today() == date(2026, 12, 4)

    seen_today = {}

    class SpyEngine:
        retrieval_timeout = 1
        limits = SimpleNamespace(read_timeout_seconds=1)

        async def answer(self, text, sid, context, *, today=None, previous_result=None):
            seen_today["today"] = today
            return {"scope": {}, "status": "ASK_CLARIFICATION", "message": "ok"}

    doc = chat_logic.new_document(str(uuid4()), str(uuid4()))
    asyncio.run(chat_logic.append_turn(doc, "giá FPT hôm nay", SpyEngine()))
    assert seen_today["today"] == date(2026, 12, 4)
    assert seen_today["today"] == fixed_utc.astimezone(VIETNAM).date()


# --- High #6: Conditional assessment carries explicit non-advice disclaimer ---

def test_conditional_assessment_explicitly_disclaims_personalized_advice():
    sample = {
        "scope": {"companies": ["FPT"]},
        "evidence_pack": {
            "items": [
                {
                    "evidence_id": "trend",
                    "source_type": "PRICE_TREND",
                    "snapshot": {
                        "trend": {
                            "source": {"approval_status": "APPROVED"},
                            "horizons": {"20": {"label": "UP"}, "200": {"label": "UP"}},
                        }
                    },
                }
            ]
        },
        "answering": {
            "status": "DRAFT_READY",
            "draft": "Dữ kiện xu hướng đã xác minh.",
            "claims": [{"text": "fact", "evidence_ids": ["trend"]}],
            "citations": [{"evidence_id": "trend", "citation_number": 1}],
            "manifest": {},
        },
    }
    out = attach_assessment(sample, {"side": "BUY", "horizon": "SHORT"})
    assert "không phải khuyến nghị mua/bán cá nhân hóa" in out["answering"]["draft"]
    assert "Không phải khuyến nghị mua/bán cá nhân hóa." in out["answering"]["cautions"]
