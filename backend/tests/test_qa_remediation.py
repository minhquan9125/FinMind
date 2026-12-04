"""Regression tests for QA Test Plan v2.9 remediation items (Fixes 1-4)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_ingestion, admin_jobs, admin_users, news_graph_review
from src.auth.authorization import Principal, current_principal


@pytest.fixture
def rbac_app(tmp_path, monkeypatch):
    monkeypatch.setattr(
        admin_ingestion,
        "get_settings",
        lambda: SimpleNamespace(
            admin_ingestion_directory=tmp_path,
            admin_ingest_database_url=None,
            research_corpus_version_id=str(uuid4()),
            gemini_keys_secret=SimpleNamespace(get_secret_value=lambda: ""),
            gemini_api_key=SimpleNamespace(get_secret_value=lambda: ""),
            gemini_api_keys=SimpleNamespace(get_secret_value=lambda: ""),
            openai_model="gpt-4o-mini",
            gemini_failover_timeout_seconds=10.0,
        ),
    )
    monkeypatch.setattr(
        admin_jobs,
        "get_settings",
        lambda: SimpleNamespace(admin_jobs_directory=tmp_path / "jobs"),
    )
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.include_router(admin_jobs.router)
    app.include_router(admin_users.router)
    app.include_router(news_graph_review.router)
    with TestClient(app) as client:
        yield client, app


def _set_role(app: FastAPI, role: str | None) -> None:
    app.dependency_overrides.clear()
    if role is not None:
        app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=42), frozenset({role}))


def test_fix1_uc14_source_config_and_admin_secrets_restricted_to_admin(rbac_app):
    client, app = rbac_app
    valid_source = {
        "provider": "fireant",
        "enabled": False,
        "hour": 7,
        "limit": 100,
        "symbols": ["FPT"],
        "max_pages": 5,
        "include_market": True,
        "auto_approve": False,
        "auto_index": False,
        "auto_activate": False,
    }
    # Guest -> 401
    assert client.put("/api/v1/admin/ingestion/source", json=valid_source).status_code == 401
    assert client.get("/api/v1/admin/ingestion/budget").status_code == 401
    assert client.get("/api/v1/admin/ingestion/limits").status_code == 401
    assert client.get("/api/v1/admin/ingestion/gemini-keys").status_code == 401
    assert client.get("/api/v1/admin/ingestion/openai-keys").status_code == 401
    assert client.get("/api/v1/admin/ingestion/audit").status_code == 401
    assert client.get("/api/v1/admin/ingestion/traces").status_code == 401

    # DATA_ENGINEER, EVALUATOR, RESEARCHER -> 403 on UC14 edit & admin-only config/audit/keys
    for role in ("DATA_ENGINEER", "EVALUATOR", "RESEARCHER"):
        _set_role(app, role)
        assert client.put("/api/v1/admin/ingestion/source", json=valid_source).status_code == 403
        assert client.get("/api/v1/admin/ingestion/budget").status_code == 403
        assert client.get("/api/v1/admin/ingestion/limits").status_code == 403
        assert client.get("/api/v1/admin/ingestion/gemini-keys").status_code == 403
        assert client.get("/api/v1/admin/ingestion/openai-keys").status_code == 403
        assert client.get("/api/v1/admin/ingestion/audit").status_code == 403
        assert client.get("/api/v1/admin/ingestion/traces").status_code == 403
        assert client.get("/api/v1/admin/users").status_code == 403

    # ADMINISTRATOR -> allowed
    _set_role(app, "ADMINISTRATOR")
    assert client.put("/api/v1/admin/ingestion/source", json=valid_source).status_code == 200
    assert client.get("/api/v1/admin/ingestion/budget").status_code == 200
    assert client.get("/api/v1/admin/ingestion/limits").status_code == 200
    assert client.get("/api/v1/admin/ingestion/gemini-keys").status_code == 200
    assert client.get("/api/v1/admin/ingestion/openai-keys").status_code == 200
    assert client.get("/api/v1/admin/ingestion/audit").status_code == 200
    assert client.get("/api/v1/admin/ingestion/traces").status_code == 200


def test_fix1_uc15_16_17_20_data_ops_allow_data_engineer_and_deny_evaluator_researcher(rbac_app, monkeypatch):
    client, app = rbac_app
    from src.documents import admin_ingestion as doc_ing
    monkeypatch.setattr(doc_ing, "collect_fireant", lambda limit, **scope: ([], []))

    # DATA_ENGINEER can read source config, trigger crawl, inspect jobs/articles, read admin/jobs
    _set_role(app, "DATA_ENGINEER")
    assert client.get("/api/v1/admin/ingestion/source").status_code == 200
    assert client.post("/api/v1/admin/ingestion/crawl?limit=1&symbol=FPT").status_code == 202
    assert client.get("/api/v1/admin/ingestion/jobs").status_code == 200
    assert client.get("/api/v1/admin/ingestion/articles").status_code == 200
    assert client.get("/api/v1/admin/ingestion/articles/selection").status_code == 200
    assert client.post("/api/v1/admin/ingestion/auto-review").status_code == 200
    assert client.get("/api/v1/admin/jobs").status_code == 200

    # EVALUATOR and RESEARCHER are denied on UC15/16/17/20 ops and admin/jobs
    for role in ("EVALUATOR", "RESEARCHER"):
        _set_role(app, role)
        assert client.get("/api/v1/admin/ingestion/source").status_code == 403
        assert client.post("/api/v1/admin/ingestion/crawl?limit=1&symbol=FPT").status_code == 403
        assert client.get("/api/v1/admin/ingestion/jobs").status_code == 403
        assert client.get("/api/v1/admin/ingestion/articles").status_code == 403
        assert client.get("/api/v1/admin/jobs").status_code == 403


def test_fix1_uc21_evaluation_allows_evaluator_and_admin_only(rbac_app):
    client, app = rbac_app
    # EVALUATOR and ADMINISTRATOR allowed
    for role in ("EVALUATOR", "ADMINISTRATOR"):
        _set_role(app, role)
        assert client.get("/api/v1/admin/ingestion/evaluation/questions").status_code == 200
        assert client.get("/api/v1/admin/ingestion/evaluation/runs").status_code == 200

    # DATA_ENGINEER and RESEARCHER denied
    for role in ("DATA_ENGINEER", "RESEARCHER"):
        _set_role(app, role)
        assert client.get("/api/v1/admin/ingestion/evaluation/questions").status_code == 403
        assert client.get("/api/v1/admin/ingestion/evaluation/runs").status_code == 403


def test_fix1_news_graph_review_allows_data_engineer_and_blocks_researcher_evaluator(rbac_app, monkeypatch):
    from src.graph_review.adapters import from_envelope
    from tests.test_news_graph_contract import payload

    client, app = rbac_app
    body = {
        "graph_version_id": str(uuid4()),
        "candidate": from_envelope(payload())[0],
        "note": "Đã đối chiếu nguồn và ngày trong nội dung.",
    }
    class _Conn:
        async def close(self): pass
    async def _connect(*args): return _Conn()
    async def _approve(conn, actor, gid, candidate, note):
        return {"review_id": str(uuid4()), "result": {"status": "APPROVED"}, "revision": 1}
    monkeypatch.setattr(news_graph_review, "connect_writer", _connect)
    monkeypatch.setattr(news_graph_review, "approve_news", _approve)

    _set_role(app, "DATA_ENGINEER")
    res = client.post("/api/v1/admin/news-graph/approve", json=body)
    assert res.status_code == 200 and res.json()["status"] == "APPROVED"

    for role in ("RESEARCHER", "EVALUATOR"):
        _set_role(app, role)
        assert client.post("/api/v1/admin/news-graph/approve", json=body).status_code == 403


def test_fix2_daily_budget_hard_stop_blocks_before_provider_call(tmp_path):
    import asyncio
    from src.b1_answering.application.service import complete_retrieval
    from src.b1_answering.core.policy import Budget, Limits
    from src.documents.api_budget import ApiBudget, CachedBudgetGate
    from src.documents.research_metrics import ResearchMetrics

    # 1. Configure paid daily budget and record usage exceeding limit
    budget_store = ApiBudget(tmp_path)
    cfg = {
        "mode": "paid",
        "period": "day",
        "limit_usd": "0.000010",
        "warn_at": 80,
        "rates": [{"model": "gemini-3.5-flash-lite", "input_per_million": "1", "output_per_million": "2"}],
    }
    version = budget_store.save(cfg, "admin", "enforce daily hard stop", None)
    metrics = ResearchMetrics(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    metrics.record(
        str(uuid4()),
        now_iso,
        120,
        {"scope": {"companies": ["FPT"]}, "answering": {"status": "DRAFT_READY", "reason_code": "SUCCESS"}},
        [{"model": "gemini-3.5-flash-lite", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}],
    )

    snap = budget_store.snapshot()
    assert snap["usage"]["enforcement"] == "HARD_STOP"
    assert snap["usage"]["exceeded"] is True

    # 2. Provider must NEVER be invoked when HARD_STOP triggers
    class ForbiddenProvider:
        limits = Limits.load()

        async def count_tokens(self, req):
            raise AssertionError("count_tokens must not be called when daily budget is exceeded")

        async def generate(self, req):
            raise AssertionError("generate must not be called when daily budget is exceeded")

    gate = CachedBudgetGate(tmp_path)
    limits = Limits.load()
    req_budget = Budget(limits, daily_budget_gate=gate)
    retrieval_result = {
        "status": "EVIDENCE_READY",
        "execution_mode": "FIXTURE",
        "scope": {"companies": ["FPT"], "periods": ["FY2024"], "source_type": "BCTC"},
        "evidence_pack": {
            "schema_version": "1.0",
            "query_id": "q-budget-test",
            "data_version": {"kind": "INDEX", "id": "idx-v1"},
            "items": [
                {
                    "evidence_id": "E1",
                    "source_id": "doc-1",
                    "chunk_id": "chunk-1",
                    "source_sha256": "a" * 64,
                    "locator": {"page_number": 1},
                    "passage": "Doanh thu thuần FPT năm 2024 đạt 62.849 tỷ đồng.",
                }
            ],
        },
    }

    out = asyncio.run(
        complete_retrieval(
            "Doanh thu FPT 2024?",
            retrieval_result,
            provider=ForbiddenProvider(),
            limits=limits,
            budget=req_budget,
        )
    )
    assert out["answering"]["status"] == "BUDGET_EXCEEDED"
    assert out["answering"]["reason_code"] == "DAILY_BUDGET_EXCEEDED"
    assert any(ev.get("event") == "daily_budget_hard_stop" for ev in out["answering"]["trace"])

    # 2b. Auxiliary NLU fallback must also NOT call provider when HARD_STOP triggers
    from src.retrieval_orchestration.system_help import classify_with_llm
    assert asyncio.run(classify_with_llm(ForbiddenProvider(), req_budget, "ở đây xem được mấy con")) is None

    # 3. Raising budget limit invalidates cache immediately and allows requests again
    budget_store.save({**cfg, "limit_usd": "10.000000"}, "admin", "increase cap", version)
    allowed, usage = gate()
    assert allowed is True and usage["exceeded"] is False

    # 4. Switching to free mode never triggers HARD_STOP
    version2 = budget_store.configuration()["version"]
    budget_store.save({**cfg, "mode": "free", "limit_usd": "0.000001"}, "admin", "free tier", version2)
    allowed_free, _ = gate()
    assert allowed_free is True


def test_fix3_fr20_export_includes_period_unit_locator_and_missing_data_without_leaking_ids():
    import json
    from src.retrieval_orchestration.chat_export import build_export, render_txt

    rich_doc = {
        "session_id": "s-fr20",
        "messages": [
            {"role": "user", "content": "Doanh thu thuần FPT năm 2024?", "timestamp": "2026-11-20T03:00:00+00:00"},
            {
                "role": "assistant",
                "content": "Doanh thu thuần năm 2024 đạt 62.849 tỷ đồng. [1]",
                "timestamp": "2026-11-20T03:00:05+00:00",
                "result": {
                    "status": "EVIDENCE_READY",
                    "scope": {"companies": ["FPT"], "periods": ["FY2024"], "unit": "tỷ đồng"},
                    "evidence_pack": {"items": [{"evidence_id": "secret-eid"}]},
                    "answering": {
                        "status": "DRAFT_READY",
                        "citations": [
                            {
                                "citation_number": 1,
                                "title": "BCTC Hợp nhất FPT 2024",
                                "source_type": "BCTC",
                                "period": "FY2024",
                                "unit": "tỷ đồng",
                                "evidence_id": "00000000-0000-0000-0000-000000000099",
                                "content_sha256": "b" * 64,
                                "locator": {
                                    "page_number": 12,
                                    "section": "Báo cáo KQKD",
                                    "table_id": "IS-01",
                                    "url": "https://example.vn/bctc-fpt-2024.pdf",
                                },
                            }
                        ],
                    },
                },
            },
            {"role": "user", "content": "Doanh thu FPT năm 2030?", "timestamp": "2026-11-20T03:01:00+00:00"},
            {
                "role": "assistant",
                "content": "Chưa có dữ liệu năm 2030 trong kho nguồn.",
                "timestamp": "2026-11-20T03:01:02+00:00",
                "result": {
                    "status": "INSUFFICIENT_EVIDENCE",
                    "scope": {"companies": ["FPT"], "periods": ["2030"]},
                    "answering": {
                        "status": "INSUFFICIENT_EVIDENCE",
                        "reason_code": "REQUESTED_PERIOD_NOT_IN_SOURCE",
                        "message": "Kho nguồn chưa có báo cáo năm 2030.",
                        "citations": [],
                    },
                },
            },
        ],
    }

    data = build_export(rich_doc)
    dumped = json.dumps(data, ensure_ascii=False)
    # Never leak internal IDs, hashes or raw evidence_pack
    assert "evidence_id" not in dumped
    assert "b" * 64 not in dumped
    assert "evidence_pack" not in dumped

    # FR20 metadata present in JSON
    assert "FY2024" in data["periods"]
    assert "tỷ đồng" in data["units"]
    assert len(data["missing_data_notices"]) == 1
    assert "2030" in data["missing_data_notices"][0]

    src = data["turns"][0]["sources"][0]
    assert src["period"] == "FY2024"
    assert src["unit"] == "tỷ đồng"
    assert "BCTC" in src["locator"] and "Trang 12" in src["locator"] and "Báo cáo KQKD" in src["locator"] and "Bảng IS-01" in src["locator"]
    assert data["turns"][1]["missing_data_notice"] and "2030" in data["turns"][1]["missing_data_notice"]

    # FR20 metadata present in TXT
    txt = render_txt(data)
    assert "Kỳ báo cáo: FY2024" in txt
    assert "Đơn vị: tỷ đồng" in txt
    assert "Trang 12" in txt and "Báo cáo KQKD" in txt and "Bảng IS-01" in txt
    assert "Lưu ý thiếu dữ liệu:" in txt and "2030" in txt


def test_fix4_logout_immediately_revokes_access_jwt_with_and_without_restart(monkeypatch):
    """TC_S6_114: Post-logout access JWT must immediately return 401 (both in-memory and DB-backed)."""
    from fastapi import Depends
    from src.api.routers import auth as auth_router
    from src.auth import authorization, repository, revocation
    from src.auth.rate_limiter import login_limiter
    from src.auth.service import hash_password

    revocation.reset()
    login_limiter.reset()

    user_id = uuid4()
    pwd_hash = hash_password("LogoutTest!2026")
    sessions: dict[UUID, dict] = {}

    class FakePool:
        async def execute(self, sql, *args):
            if "INSERT INTO public.sessions" in sql:
                sid, uid, thash, exp = args
                sessions[sid] = {"user_id": uid, "token_hash": thash, "revoked_at": None, "expires_at": exp}
                return "INSERT 0 1"
            return "UPDATE 1"

        async def fetchrow(self, sql, *args):
            if "WHERE lower(email)" in sql:
                return {
                    "user_id": user_id,
                    "email": "logout.test@finmind.vn",
                    "full_name": "Logout Tester",
                    "password_hash": pwd_hash,
                    "is_active": True,
                }
            if "WHERE user_id = $1" in sql:
                return {"user_id": user_id, "password_hash": pwd_hash, "is_active": True}
            return None

        async def fetch(self, sql, *args):
            if "FROM public.user_roles" in sql:
                return [{"role_code": "RESEARCHER"}]
            return []

        async def fetchval(self, sql, *args):
            if "UPDATE public.sessions" in sql and "WHERE token_hash = $1" in sql:
                thash = args[0]
                for sid, row in sessions.items():
                    if row["token_hash"] == thash and row["revoked_at"] is None:
                        row["revoked_at"] = datetime.now(timezone.utc)
                        return sid
                return None
            if "UPDATE public.sessions" in sql and "WHERE session_id = $1" in sql:
                sid = args[0]
                row = sessions.get(sid)
                if row and row["revoked_at"] is None:
                    row["revoked_at"] = datetime.now(timezone.utc)
                    return sid
                return None
            if "SELECT 1" in sql and "FROM public.sessions" in sql:
                sid = args[0]
                row = sessions.get(sid)
                if row and row["revoked_at"] is None and row["expires_at"] > datetime.now(timezone.utc):
                    return 1
                return None
            return None

    fake_pool = FakePool()
    monkeypatch.setattr(auth_router, "get_pool", lambda: fake_pool)
    monkeypatch.setattr(authorization, "get_pool", lambda: fake_pool)

    app = FastAPI()
    app.include_router(auth_router.router)

    @app.get("/api/protected/ping")
    async def ping(principal: Principal = Depends(current_principal)):
        return {"user_id": str(principal.user_id), "roles": sorted(principal.roles)}

    with TestClient(app) as client:
        # 1. Login -> obtain access_token (with sid claim) and refresh_token
        login_res = client.post(
            "/api/v1/auth/login",
            json={"email": "logout.test@finmind.vn", "password": "LogoutTest!2026"},
        )
        assert login_res.status_code == 200
        tokens = login_res.json()["data"]
        access_jwt = tokens["access_token"]
        refresh_tok = tokens["refresh_token"]
        headers = {"Authorization": f"Bearer {access_jwt}"}

        # 2. Before logout, access JWT works
        assert client.get("/api/protected/ping", headers=headers).status_code == 200

        # 3. Logout sending ONLY refresh_token (no Authorization header)
        logout_res = client.post("/api/v1/auth/logout", json={"refresh_token": refresh_tok})
        assert logout_res.status_code == 204

        # 4. Immediately after logout -> 401 (in-memory hit)
        after_logout = client.get("/api/protected/ping", headers=headers)
        assert after_logout.status_code == 401

        # 5. Even if in-memory cache is cleared (simulating server restart) -> STILL 401 (DB sessions.revoked_at check)
        revocation.reset()
        after_restart = client.get("/api/protected/ping", headers=headers)
        assert after_restart.status_code == 401

        # 6. Bearer-header logout also revokes legacy JWTs that have no sid claim
        from src.auth.service import create_access_token
        from src.core.config import get_settings
        legacy_jwt = create_access_token(user_id, get_settings(), ["RESEARCHER"])
        legacy_headers = {"Authorization": f"Bearer {legacy_jwt}"}
        assert client.get("/api/protected/ping", headers=legacy_headers).status_code == 200
        res2 = client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": "z" * 48},
            headers=legacy_headers,
        )
        assert res2.status_code == 204
        assert client.get("/api/protected/ping", headers=legacy_headers).status_code == 401
