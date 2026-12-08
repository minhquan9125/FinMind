"""End-to-end regression suite for QA Review v11.5 remediations & B3 integration."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src import main
from src.auth import revocation
from src.auth.rate_limiter import auth_endpoint_limiter, login_limiter
from src.auth.service import hash_password
from src.b1_answering.application.service import complete_retrieval
from src.b3_verification.service import enabled as b3_enabled, request as b3_request
from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.api_budget import ApiBudget
from src.documents.evaluation_runner import EvaluationStore
from src.documents.evaluation_set import parse_golden
from src.documents.research_metrics import ResearchMetrics
from src.retrieval_orchestration.financial_operations import answer_operation, plan_operation
from src.retrieval_orchestration.hybrid_router.decision_engine import DecisionEngine, ScopeResolver
from src.retrieval_orchestration.live_research import LiveResearchService, analyze_live
from src.retrieval_orchestration.price_analytics import PriceAnalytics


@pytest.fixture(autouse=True)
def _clean_auth_state():
    saved = dict(main.app.dependency_overrides)
    login_limiter.reset()
    auth_endpoint_limiter.reset()
    revocation.reset()
    yield
    main.app.dependency_overrides.clear()
    main.app.dependency_overrides.update(saved)
    login_limiter.reset()
    auth_endpoint_limiter.reset()
    revocation.reset()


def test_tc_s1_017_golden_question_without_source_locator_is_not_verified():
    raw = """### Q01
*Phân loại: bctc*
- **Câu hỏi**: Doanh thu FPT năm 2024 là bao nhiêu?
- **Đáp án chuẩn**: `62.849 tỷ đồng`.
- **Trạng thái**: ✅ Đã xác thực.

### Q02
*Phân loại: bctc*
- **Câu hỏi**: Lợi nhuận VCB năm 2024?
- **Đáp án chuẩn**: `42.236 tỷ đồng`.
- **Tài liệu gốc**: BCTC hợp nhất kiểm toán 2024, trang 6.
- **Trạng thái**: ✅ Đã xác thực.
"""
    items = parse_golden(raw)
    assert len(items) == 2
    assert items[0]["id"] == "Q01" and items[0]["verified"] is False
    assert items[1]["id"] == "Q02" and items[1]["verified"] is True


def test_tc_s2_006_missing_date_or_company_is_quarantined(tmp_path):
    q = Queue(tmp_path)
    base = {
        "source": "fireant",
        "url": "https://fireant.vn/bai-viet/fpt-tang-truong/1001",
        "title": "Doanh thu công nghệ tăng trưởng mạnh",
        "content": " ".join(["Nội dung bài báo đủ dài để kiểm thử quy trình kiểm duyệt tự động."] * 6),
        "published_at": "2026-11-05T08:00:00+07:00",
        "symbols": ["FPT"],
        "raw": {"type": 1, "postID": 1001},
    }
    # 1. Missing company/symbols -> QUARANTINED
    no_company = {**base, "url": "https://fireant.vn/bai-viet/no-sym/1002", "symbols": [], "raw": {"type": 1, "postID": 1002}}
    j1, _ = q.create_job("CRAWL", "tester")
    crawl_job(q, j1, lambda limit: ([no_company], []))
    assert q.auto_review("tester") == {"approved": 0, "quarantined": 1}

    # 2. Missing publication date -> QUARANTINED
    q2 = Queue(tmp_path / "second")
    no_date = {**base, "url": "https://fireant.vn/bai-viet/no-date/1003", "published_at": "", "raw": {"type": 1, "postID": 1003}}
    j2, _ = q2.create_job("CRAWL", "tester")
    crawl_job(q2, j2, lambda limit: ([no_date], []))
    assert q2.auto_review("tester") == {"approved": 0, "quarantined": 1}


def test_tc_s5_017_and_048_financial_growth_percentage_and_zero_base():
    from src.b1_answering.core.policy import Budget, Limits
    from src.documents.db_chunking import chunk_document, financial_documents

    cid, iid = str(uuid4()), str(uuid4())

    class FakeRetriever:
        def __init__(self, first_val: int, second_val: int):
            self.rows = {"2023": first_val, "2024": second_val}

        async def retrieve(self, question, scope):
            period = scope["periods"][0]
            metric = scope["metric_code"]
            doc = financial_documents(
                [
                    dict(
                        report_id="test-" + period,
                        period_code=period,
                        symbol="FPT",
                        company_name="FPT",
                        statement_scope="CONSOLIDATED",
                        section="INCOME_STATEMENT",
                        code=metric,
                        canonical_name="Doanh thu thuần",
                        observation_id=metric + period,
                        value=self.rows[period],
                        unit="VND",
                    )
                ],
                renderer_version="db-financial-v3",
            )[0]
            ch = chunk_document(doc)[0]
            return {
                "schema_version": "1.1",
                "query_id": str(uuid4()),
                "corpus_version_id": cid,
                "data_version": {"kind": "INDEX", "id": iid},
                "items": [
                    dict(
                        evidence_id=ch.chunk_id,
                        chunk_id=ch.chunk_id,
                        source_id=doc.document_id,
                        source_type="BCTC",
                        source_sha256="a" * 64,
                        content_sha256=ch.content_hash,
                        source_verified=True,
                        locator=ch.locator,
                        passage=ch.text,
                        title="FPT",
                        score={"type": "RRF", "value": 1.0},
                    )
                ],
            }

    question = "Tăng trưởng doanh thu thuần FPT năm 2024 so với 2023?"
    decision = analyze_live(question)
    plan = plan_operation(question, decision)
    assert plan is not None

    # TC_S5_017: 100_000_000 -> 120_000_000 includes +20.00%
    res_growth = asyncio.run(
        answer_operation(question, plan, FakeRetriever(100_000_000, 120_000_000), Budget(Limits.load()))
    )
    draft = res_growth["answering"]["draft"]
    assert "20.00%" in draft or "20%" in draft or "20,00%" in draft
    assert res_growth["answering"]["calculation"]["value"] == "20.00"
    assert res_growth["answering"]["calculation"]["percent_change"] == "20.00"

    # TC_S5_048: 0 -> 120_000_000 explains undefined percentage on zero base
    res_zero = asyncio.run(
        answer_operation(question, plan, FakeRetriever(0, 120_000_000), Budget(Limits.load()))
    )
    zero_text = res_zero["answering"]["draft"].lower()
    assert ("không tính" in zero_text or "không thể" in zero_text) and "0" in zero_text


def test_tc_s5_023_045_046_price_analytics_boundaries():
    class FakePriceStore:
        def __init__(self, rows):
            self.rows = rows

        async def symbols(self):
            return ["FPT"]

        async def bars(self, symbol, start, end):
            return [b for b in self.rows if start <= b["date"] < end]

    today = date(2024, 12, 31)

    # TC_S5_045: reversed date range returns NO_DATA instead of swapping
    store_ok = FakePriceStore([
        {"date": date(2024, 1, 2), "open": Decimal("95"), "high": Decimal("101"), "low": Decimal("94"), "close": Decimal("100"), "volume": 1000},
        {"date": date(2024, 12, 30), "open": Decimal("108"), "high": Decimal("112"), "low": Decimal("107"), "close": Decimal("110"), "volume": 1200},
    ])
    rev = asyncio.run(PriceAnalytics(store_ok).answer("Giá đóng cửa FPT từ 31/12/2024 đến 01/01/2024 tăng bao nhiêu %?", today))
    assert rev is not None and rev["status"] == "NO_DATA"

    # TC_S5_046: single session in range cannot compute movement
    store_one = FakePriceStore([
        {"date": date(2024, 1, 2), "open": Decimal("100"), "high": Decimal("100"), "low": Decimal("100"), "close": Decimal("100"), "volume": 1000},
    ])
    one = asyncio.run(PriceAnalytics(store_one).answer("Giá đóng cửa FPT từ 02/01/2024 đến 03/01/2024 biến động thế nào?", today))
    assert one is not None and one["status"] == "NO_DATA"
    assert "không đủ" in one["message"].lower() or "không thể" in one["message"].lower()

    # TC_S5_023: zero or None base price does not crash or emit %
    for bad_base in (Decimal("0"), None):
        store_bad = FakePriceStore([
            {"date": date(2024, 1, 2), "open": bad_base, "high": bad_base, "low": bad_base, "close": bad_base, "volume": 1000},
            {"date": date(2024, 1, 3), "open": Decimal("110"), "high": Decimal("110"), "low": Decimal("110"), "close": Decimal("110"), "volume": 1200},
        ])
        bad_res = asyncio.run(PriceAnalytics(store_bad).answer("Giá đóng cửa FPT từ 02/01/2024 đến 04/01/2024 tăng bao nhiêu %?", today))
        assert bad_res is not None and bad_res["status"] == "NO_DATA"
        assert "%" not in bad_res["message"]


def test_tc_s6_064_weekly_budget_aggregation(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_STATE_BACKEND", "sqlite")
    metrics = ResearchMetrics(tmp_path)
    budget = ApiBudget(tmp_path)
    budget.save(
        {
            "mode": "paid",
            "period": "week",
            "limit_usd": "10",
            "warn_at": 80,
            "rates": [{"model": "gemini-2.5-flash", "input_per_million": "1", "output_per_million": "2"}],
        },
        actor="admin",
        reason="Weekly budget test",
        expected_version=None,
    )
    vn = timezone(timedelta(hours=7))
    prev_sun = datetime(2026, 11, 29, 23, 0, tzinfo=vn)
    mon = datetime(2026, 11, 30, 9, 0, tzinfo=vn)
    wed = datetime(2026, 12, 2, 10, 0, tzinfo=vn)
    metrics.record(
        str(uuid4()),
        prev_sun.astimezone(timezone.utc).isoformat(),
        10,
        {"status": "DRAFT_READY", "answering": {"status": "DRAFT_READY"}},
        [{"model": "gemini-2.5-flash", "usage": {"input_tokens": 900, "output_tokens": 50, "total_tokens": 950}}],
    )
    metrics.record(
        str(uuid4()),
        mon.astimezone(timezone.utc).isoformat(),
        10,
        {"status": "DRAFT_READY", "answering": {"status": "DRAFT_READY"}},
        [{"model": "gemini-2.5-flash", "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}],
    )
    metrics.record(
        str(uuid4()),
        wed.astimezone(timezone.utc).isoformat(),
        10,
        {"status": "DRAFT_READY", "answering": {"status": "DRAFT_READY"}},
        [{"model": "gemini-2.5-flash", "usage": {"input_tokens": 200, "output_tokens": 30, "total_tokens": 230}}],
    )
    snap = budget.snapshot(at=wed)
    assert snap["usage"]["period"] == "week"
    assert Decimal(snap["usage"]["used_usd"]) == Decimal("0.0004")


def test_tc_s6_091_096_097_and_tc_s3_011_preserved():
    # TC_S6_091: "Có nên mua FPT không?" stops before retrieval with UNSUPPORTED / UNSUPPORTED_ADVICE
    class BoomRetriever:
        async def retrieve(self, *a, **kw):
            raise AssertionError("Retriever must not be called for direct buy advice")

    service = LiveResearchService(BoomRetriever())
    advice = asyncio.run(service.answer("Có nên mua FPT không?", "sess-1", today=date(2026, 11, 20)))
    assert advice["status"] in {"UNSUPPORTED", "UNSUPPORTED_ADVICE"}
    assert advice["reason_code"] == "UNSUPPORTED_ADVICE"
    assert advice.get("evidence_pack") is None

    # TC_S6_096: "tại HCM", "ATM", "SME", "lên", "như" never inject bogus tickers alongside VCB
    class EmptyContentRetriever:
        async def retrieve(self, _q, scope):
            assert scope["companies"] == ["VCB"]
            return {"query_id": "q-vcb", "items": []}

    vcb_service = LiveResearchService(EmptyContentRetriever())
    for vcb_q in (
        "Chi nhánh Vietcombank tại HCM năm 2024",
        "Vietcombank có bao nhiêu máy ATM tại HCM?",
        "Vietcombank có bao nhiêu máy ATM?",
        "Dư nợ SME của Vietcombank năm 2024",
        "Lợi nhuận Vietcombank tăng lên như thế nào năm 2024?",
    ):
        loc = analyze_live(vcb_q, today=date(2026, 11, 20))
        assert loc["scope"]["companies"] == ["VCB"], vcb_q
        assert ScopeResolver().resolve(vcb_q).scope.companies == ["VCB"], vcb_q
        ans = asyncio.run(vcb_service.answer(vcb_q, "sess-vcb", today=date(2026, 11, 20)))
        assert ans["scope"]["companies"] == ["VCB"], vcb_q
        assert ans.get("reason_code") != "AMBIGUOUS_CONTENT_COMPANY", vcb_q

    # TC_S6_097: VI, unaccented VI, and EN keep FPT / 2024 / REVENUE
    for q in ("Doanh thu FPT năm 2024", "doanh thu fpt nam 2024", "FPT revenue 2024"):
        parsed = analyze_live(q, today=date(2026, 11, 20))
        scope = parsed["scope"]
        assert scope["companies"] == ["FPT"]
        assert scope["periods"] == ["2024"]
        assert (scope.get("metric_code") or scope.get("_pending_metric")) == "REVENUE"

    # TC_S3_011 intentionally preserved: missing period defaults to LATEST_AVAILABLE_PERIOD
    stub_predictor = SimpleNamespace(predict=lambda _q: (0.05, 0.95), model_version="fixture-model")
    d = DecisionEngine(stub_predictor).decide("Doanh thu FPT là bao nhiêu?")
    assert d.decision == "SEARCH" and d.scope.periods == ["LATEST_AVAILABLE_PERIOD"]


def test_tc_s6_112_warmup_timeout_sets_warmup_timeout_reason(monkeypatch):
    async def slow_warmup(*a, **kw):
        await asyncio.sleep(0.2)
        return {"backend": "hybrid", "index_version_id": "idx"}

    monkeypatch.setattr(main.settings, "research_chat_live", True)
    monkeypatch.setattr(main.settings, "research_warmup_enabled", True)
    monkeypatch.setattr(main.settings, "research_warmup_timeout_seconds", 0.01)
    monkeypatch.setattr(main.hybrid_router, "warmup_router", lambda: None)
    monkeypatch.setattr("src.retrieval_orchestration.live_research.DenseEvidenceRetriever.warmup", slow_warmup)

    asyncio.run(main.warmup_research(main.app))
    state = main.app.state.research_warmup
    assert state["status"] == "failed"
    assert state["reason_code"] == "WARMUP_TIMEOUT"


def test_tc_s6_114_mocked_repo_logout_without_bearer_invalidates_access_jwt(monkeypatch, tmp_path):
    uid = uuid4()
    pw_hash = hash_password("ValidPass123!")
    monkeypatch.setattr("src.api.routers.auth.get_pool", lambda: object())
    monkeypatch.setattr("src.auth.authorization.get_pool", lambda: object())
    monkeypatch.setattr(
        "src.auth.repository.find_user_by_email",
        lambda pool, email: asyncio.sleep(
            0, result={"user_id": uid, "email": email, "full_name": "Admin", "password_hash": pw_hash, "is_active": True}
        ),
    )
    monkeypatch.setattr(
        "src.auth.repository.find_user_by_id",
        lambda pool, u: asyncio.sleep(
            0, result={"user_id": uid, "password_hash": pw_hash, "is_active": True}
        ),
    )
    monkeypatch.setattr("src.auth.repository.get_user_roles", lambda pool, u: asyncio.sleep(0, result=["ADMINISTRATOR"]))
    monkeypatch.setattr("src.auth.repository.create_session", lambda *a, **kw: asyncio.sleep(0, result=None))
    monkeypatch.setattr("src.auth.repository.record_login", lambda *a, **kw: asyncio.sleep(0))
    monkeypatch.setattr("src.auth.repository.revoke_session", lambda *a, **kw: asyncio.sleep(0, result=None))

    c = TestClient(main.app)
    login_res = c.post("/api/v1/auth/login", json={"email": "admin@finmind.vn", "password": "ValidPass123!"})
    assert login_res.status_code == 200
    tokens = login_res.json()["data"]
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    assert c.get("/api/v1/admin/ingestion/gemini-keys", headers=headers).status_code == 200
    logout_res = c.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert logout_res.status_code == 204
    assert c.get("/api/v1/admin/ingestion/gemini-keys", headers=headers).status_code == 401


def test_tc_s6_140_second_reviewer_schema_and_independence(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_STATE_BACKEND", "sqlite")
    store = EvaluationStore(tmp_path)
    run_id = store.create("evaluator-A", 5)
    saved = store.get(run_id)
    assert "second_reviewer" in saved and saved["second_reviewer"] is None
    assert "adjudication" in saved and saved["adjudication"] == {}

    with pytest.raises(ValueError, match="SECOND_REVIEWER_MUST_BE_INDEPENDENT"):
        store.assign_second_reviewer(run_id, "evaluator-A", {"agreed": True})

    updated = store.assign_second_reviewer(run_id, "evaluator-B", {"agreed": True, "notes": "Độc lập"})
    assert updated["second_reviewer"] == "evaluator-B"
    assert updated["adjudication"]["agreed"] is True


def test_b3_module_integrated_and_default_off():
    assert b3_enabled() is False
    with pytest.raises(ValueError):
        b3_enabled("yes")
    req = b3_request(
        "evidence_gate",
        "Doanh thu FPT 2024?",
        {"companies": ["FPT"], "_secret_key": "DO_NOT_SEND"},
        [{"evidence_id": "e1", "source_type": "FINANCIAL_STATEMENT", "company_id": "FPT", "period": "2024", "passage": "Doanh thu 100"}],
    )
    serialized = json.dumps(req)
    assert "DO_NOT_SEND" not in serialized
    assert callable(complete_retrieval)
