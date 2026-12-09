"""Regression tests for chat backend upgrade steps 1-6."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.api.routers import research_chat
from src.core import db as core_db
from src.documents.research_metrics import ObservedResearch, ResearchMetrics
from src.retrieval_orchestration import chat_logic, live_research
from src.retrieval_orchestration.chat_types import MAX_BYTES, ChatError
from src.retrieval_orchestration.postgres_sessions import PostgresSessionStore


def test_step1_log_failure_hides_secret_message(caplog):
    with caplog.at_level(logging.ERROR, logger=research_chat.logger.name):
        try:
            raise RuntimeError("postgresql://secret_user:secret_pass@vps/finmind")
        except Exception as exc:
            research_chat._log_failure("send", exc)
    assert any("research_chat_send_failed" in r.message and "RuntimeError" in r.message for r in caplog.records)
    assert all("secret_pass" not in r.message and "secret_user" not in r.message for r in caplog.records)


def test_step2_pgvector_registration_logs_warning_when_all_fail(caplog):
    async def run():
        with patch.object(core_db, "register_vector", AsyncMock(side_effect=RuntimeError("no vector"))):
            with caplog.at_level(logging.WARNING, logger=core_db.logger.name):
                await core_db._init_connection(object())

    asyncio.run(run())
    assert any("pgvector_registration_failed" in r.message and "RuntimeError" in r.message for r in caplog.records)


def test_step2_pgvector_registration_no_warning_on_fallback_success(caplog):
    async def run():
        calls = {"n": 0}

        async def flaky(conn, schema=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("not in public")

        with patch.object(core_db, "register_vector", side_effect=flaky):
            with caplog.at_level(logging.WARNING, logger=core_db.logger.name):
                await core_db._init_connection(object())

    asyncio.run(run())
    assert not any("pgvector_registration_failed" in r.message for r in caplog.records)


def test_step3_timing_logs_emitted(caplog, tmp_path):
    owner = str(uuid4())
    sid = str(uuid4())
    base_doc = chat_logic.new_document(owner, sid)
    base_doc["metadata"]["execution_mode"] = "LIVE"

    class FakeRepo:
        async def claim(self, o, s, rev, seconds):
            return base_doc, str(uuid4())

        async def commit(self, o, s, lease, rev, doc):
            return None

        async def release(self, o, s, lease):
            return None

    class FakeEngine:
        retrieval_timeout = 5
        limits = SimpleNamespace(read_timeout_seconds=5)

        async def answer(self, question, session_id, context=None, *, previous_result=None, today=None):
            async with live_research.stage("retrieval"):
                await asyncio.sleep(0.01)
            return {
                "request_id": str(uuid4()),
                "query_id": None,
                "execution_mode": "LIVE",
                "b1_decision": "ANSWER",
                "status": "EVIDENCE_READY",
                "reason_code": "OK",
                "scope": {"companies": ["FPT"]},
                "evidence_pack": None,
                "errors": [],
                "message": "ok",
                "answering": {"status": "DRAFT_READY", "draft": "ok", "citations": []},
            }

    observed = ObservedResearch(FakeEngine(), ResearchMetrics(tmp_path), background=False)
    store = PostgresSessionStore(engine=observed, repository=FakeRepo())

    async def run():
        with caplog.at_level(logging.INFO):
            await store.send(owner, sid, "FPT", 0)

    asyncio.run(run())
    messages = [r.message for r in caplog.records]
    assert any("chat_turn_timing" in m and "claim_ms=" in m and "turn_ms=" in m and "commit_ms=" in m for m in messages)
    assert any("research_answer_timing" in m and "retrieval_ms=" in m and "outcome=SUCCESS" in m for m in messages)


def test_step4_retrieve_concurrent_and_preserves_order():
    corpus_id = str(uuid4())
    index_id = str(uuid4())

    class FakeEmbedder:
        model_name = "test-model"
        revision = "r1"

        def embed_query(self, text):
            return [0.1] * 1024

    retriever = live_research.DenseEvidenceRetriever(
        pool=object(), embedder=FakeEmbedder(), corpus_version_id=corpus_id, model_ref="test-model", backend="dense"
    )

    async def fake_corpus():
        return {"index_version_id": index_id, "corpus_status": "FROZEN", "index_status": "ACTIVE", "embedding_model": "test-model"}

    retriever._corpus = fake_corpus

    def make_row(company, period):
        text = f"{company} {period} Doanh thu (REV): 100"
        return {
            "chunk_id": f"{company}-{period}",
            "document_id": f"doc-{company}",
            "title": f"BCTC {company}",
            "text": text,
            "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "source_sha256": "a" * 64,
            "locator_json": {"symbol": company, "period_code": period},
            "score": 0.9,
            "source_verified": True,
        }

    async def fake_vector_search(pool, idx, vec, k, *, company_symbol, period, **kwargs):
        await asyncio.sleep(0.08)
        return [make_row(company_symbol, period)]

    async def run():
        with patch.object(live_research.repository, "vector_search_filtered", side_effect=fake_vector_search):
            t0 = time.perf_counter()
            pack = await retriever.retrieve(
                "So sánh doanh thu",
                {"companies": ["FPT", "VCB", "BID"], "periods": ["2024"], "source_type": "BCTC", "metric_code": "REV"},
            )
            elapsed = time.perf_counter() - t0
        return pack, elapsed

    pack, elapsed = asyncio.run(run())
    assert [item["chunk_id"] for item in pack["items"]] == ["FPT-2024", "VCB-2024", "BID-2024"]
    # 3 pairs x 0.08s = 0.24s sequentially; concurrent should be noticeably faster than 0.22s.
    assert elapsed < 0.22


def test_step5_embed_cache_hits_and_invalidates_on_revision():
    calls = {"n": 0}

    class CountingEmbedder:
        model_name = "bge-m3"
        revision = "rev-1"

        def embed_query(self, text):
            calls["n"] += 1
            return [float(calls["n"])] + [0.0] * 1023

    embedder = CountingEmbedder()
    retriever = live_research.DenseEvidenceRetriever(
        pool=object(), embedder=embedder, corpus_version_id=str(uuid4()), backend="dense"
    )

    async def run():
        v1 = await retriever._embed("Doanh thu FPT")
        v1[0] = 999.0  # caller mutation must not corrupt cached vector
        v2 = await retriever._embed("Doanh thu FPT")
        embedder.revision = "rev-2"
        v3 = await retriever._embed("Doanh thu FPT")
        return v1, v2, v3

    _, v2, v3 = asyncio.run(run())
    assert calls["n"] == 2
    assert v2[0] == 1.0
    assert v3[0] == 2.0


def test_step6_validate_size_fast_path_and_limit():
    doc = chat_logic.new_document(str(uuid4()), str(uuid4()))
    with patch.object(chat_logic.json, "dumps", side_effect=AssertionError("should skip json.dumps")):
        chat_logic.validate_size(doc, raw_payload_bytes=1024)

    big_doc = chat_logic.new_document(str(uuid4()), str(uuid4()))
    big_doc["messages"].append({"role": "user", "content": "x" * (MAX_BYTES + 10)})
    with pytest.raises(ChatError) as exc_info:
        chat_logic.validate_size(big_doc, raw_payload_bytes=MAX_BYTES)
    assert exc_info.value.status == 422


def test_latest_stored_quote_fallback_when_live_unavailable():
    from datetime import date
    from decimal import Decimal
    from src.retrieval_orchestration.price_analytics import PriceAnalytics

    class FakePriceStore:
        async def symbols(self):
            return {"FPT"}

        async def bars(self, symbol, start, end):
            return [{
                "date": date(2026, 11, 26),
                "open": Decimal("45.6"),
                "high": Decimal("46.45"),
                "low": Decimal("44.5"),
                "close": Decimal("44.5"),
                "volume": 13993100,
            }]

    class UnavailableMarket:
        async def lookup(self, scope, *, previous_pack=None):
            return {"status": "SYSTEM_UNAVAILABLE", "reason_code": "PRICE_UNAVAILABLE", "message": "unavailable"}

    engine = live_research.LiveResearchService(
        retriever=object(),
        market=UnavailableMarket(),
        prices=PriceAnalytics(FakePriceStore(), today=date(2026, 12, 4)),
    )
    res = asyncio.run(engine.answer("giá fpt hôm nay", str(uuid4()), today=date(2026, 12, 4)))
    assert res["status"] == "EVIDENCE_READY"
    assert res["reason_code"] == "LATEST_STORED_PRICE"
    assert "26/11/2026" in res["answering"]["draft"]
    assert "44,5" in res["answering"]["draft"]


def test_intraday_quote_returns_today_live_when_available():
    from datetime import date, datetime, timedelta, timezone
    from decimal import Decimal
    from src.retrieval_orchestration.price_analytics import PriceAnalytics

    vn = timezone(timedelta(hours=7))

    class FakePriceStore:
        async def symbols(self):
            return {"FPT"}

        async def bars(self, symbol, start, end):
            return []

    class UnavailableMarket:
        async def lookup(self, scope, *, previous_pack=None):
            return {"status": "SYSTEM_UNAVAILABLE", "reason_code": "PRICE_UNAVAILABLE", "message": "unavailable"}

    async def fake_intraday(symbol, *, today=None):
        return {
            "symbol": symbol,
            "date": date(2026, 12, 4),
            "observed_at": datetime(2026, 12, 4, 9, 55, tzinfo=vn),
            "open": Decimal("45.8"),
            "high": Decimal("46.3"),
            "low": Decimal("45.7"),
            "close": Decimal("46.2"),
            "volume": 3500000,
            "source": "ENTRADE",
        }

    engine = live_research.LiveResearchService(
        retriever=object(),
        market=UnavailableMarket(),
        prices=PriceAnalytics(FakePriceStore(), today=date(2026, 12, 4)),
        intraday_reader=fake_intraday,
    )
    res = asyncio.run(engine.answer("giá fpt hôm nay", str(uuid4()), today=date(2026, 12, 4)))
    assert res["status"] == "EVIDENCE_READY"
    assert res["reason_code"] == "INTRADAY_PRICE_READY"
    assert "04/12/2026" in res["answering"]["draft"]
    assert "09:55" in res["answering"]["draft"]
    assert "46.200 VND" in res["answering"]["draft"]


def test_system_help_questions_comprehensive_coverage_and_guards():
    from datetime import date
    from decimal import Decimal
    from src.retrieval_orchestration.price_analytics import PriceAnalytics
    from src.retrieval_orchestration.system_help import classify_system_question

    class FakeRetriever:
        async def corpus_companies(self):
            return ["BID", "CMG", "CTG", "FPT", "VCB"]

    class FakePriceStore:
        async def symbols(self):
            return {"BID", "CMG", "CTG", "FPT", "VCB"}

        async def bars(self, symbol, start, end):
            return [{
                "date": date(2026, 12, 3),
                "open": Decimal("49.5"), "high": Decimal("49.8"),
                "low": Decimal("49.2"), "close": Decimal("49.2"), "volume": 2000000,
            }]

    engine = live_research.LiveResearchService(
        retriever=FakeRetriever(),
        prices=PriceAnalytics(FakePriceStore()),
    )
    stale_ctx = {"companies": ["FPT"], "source_type": "PRICE"}

    # 1. All ticker/company/sector inventory variations
    for q in (
        "bạn có bao nhiêu mã có thể xem",
        "có những mã nào",
        "xem được những mã cổ phiếu nào?",
        "danh sách công ty hỗ trợ",
        "hiện có mấy mã",
        "liệt kê các mã có thể tra cứu",
        "hệ thống hỗ trợ những doanh nghiệp nào",
    ):
        assert classify_system_question(q)["kind"] == "COMPANIES", q

    res_all = asyncio.run(engine.answer("bạn có bao nhiêu mã có thể xem", str(uuid4()), context=stale_ctx))
    assert res_all["reason_code"] == "SUPPORTED_COMPANIES"
    assert "5 mã cổ phiếu" in res_all["answering"]["draft"]
    assert "BID, CMG, CTG, FPT, VCB" in res_all["answering"]["draft"]

    res_bank = asyncio.run(engine.answer("có những ngân hàng nào xem được?", str(uuid4()), context=stale_ctx))
    assert res_bank["reason_code"] == "SUPPORTED_COMPANIES"
    assert "3 mã ngân hàng" in res_bank["answering"]["draft"]
    assert "BID, CTG, VCB" in res_bank["answering"]["draft"]

    res_tech = asyncio.run(engine.answer("hệ thống có những mã công nghệ nào", str(uuid4()), context=stale_ctx))
    assert res_tech["reason_code"] == "SUPPORTED_COMPANIES"
    assert "2 mã công nghệ" in res_tech["answering"]["draft"]
    assert "CMG, FPT" in res_tech["answering"]["draft"]

    # 2. Capabilities / help / how-to-use variations
    for q in (
        "bạn làm được gì",
        "FinMind có thể làm những gì?",
        "tôi có thể hỏi những gì",
        "hướng dẫn sử dụng",
        "finmind là gì",
        "có những tính năng gì",
        "ví dụ câu hỏi",
    ):
        assert classify_system_question(q)["kind"] == "CAPABILITIES", q

    res_cap = asyncio.run(engine.answer("bạn làm được gì", str(uuid4()), context=stale_ctx))
    assert res_cap["reason_code"] == "SYSTEM_CAPABILITIES"
    assert "5 mã" in res_cap["answering"]["draft"]

    # 3. Data coverage / freshness variations
    for q in (
        "bạn có những dữ liệu gì",
        "dữ liệu của FinMind lấy từ đâu",
        "dữ liệu giá cập nhật đến ngày nào",
        "kho dữ liệu gồm những gì",
    ):
        assert classify_system_question(q)["kind"] == "DATA_COVERAGE", q

    res_cov = asyncio.run(engine.answer("dữ liệu giá cập nhật đến ngày nào", str(uuid4()), context=stale_ctx))
    assert res_cov["reason_code"] == "SYSTEM_DATA_COVERAGE"
    assert "03/12/2026" in res_cov["answering"]["draft"]

    # 4. Strict negative guards: NEVER hijack real stock queries, screening, advice, or previous-turn source checks
    for q in (
        "FPT có bao nhiêu công ty con",
        "VCB có báo cáo năm nào",
        "lọc các mã có RSI thấp",
        "có những mã nào tăng mạnh nhất",
        "nên mua mã cổ phiếu nào bây giờ",
        "giúp tôi chọn mã để đầu tư",
        "nguồn đâu",
        "số liệu này lấy từ đâu",
        "tóm tắt cuộc chat",
        "so sánh doanh thu các mã ngân hàng",
    ):
        assert classify_system_question(q) is None, f"Should NOT match: {q}"


def test_layer2_llm_nlu_understands_freeform_questions_without_regex():
    from datetime import date
    from decimal import Decimal
    from src.retrieval_orchestration.price_analytics import PriceAnalytics

    class FakeRetriever:
        async def corpus_companies(self):
            return ["BID", "FPT", "VCB"]

    class FakePriceStore:
        async def symbols(self):
            return {"BID", "FPT", "VCB"}

        async def bars(self, symbol, start, end):
            return [{
                "date": date(2026, 12, 3),
                "open": Decimal("49.5"), "high": Decimal("49.8"),
                "low": Decimal("49.2"), "close": Decimal("49.2"), "volume": 2000000,
            }]

    class FakeNLUProvider:
        def __init__(self, payload):
            self.payload = payload
            self.calls = 0

        async def count_tokens(self, body):
            return 50

        async def generate(self, body):
            self.calls += 1
            return {"payload": self.payload, "usage": {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70}}

    stale_ctx = {"companies": ["FPT"], "source_type": "PRICE"}

    # Free-form phrasing NOT matching regex -> Layer 2 LLM classifies as COMPANIES -> returns live DB list
    p1 = FakeNLUProvider({"action": "COMPANIES", "sector": "ALL", "symbol": None})
    eng1 = live_research.LiveResearchService(FakeRetriever(), provider=p1, prices=PriceAnalytics(FakePriceStore()))
    r1 = asyncio.run(eng1.answer("mới vào web lần đầu cho hỏi bên em coi được mấy con thế", str(uuid4()), context=stale_ctx))
    assert p1.calls == 1
    assert r1["reason_code"] == "SUPPORTED_COMPANIES"
    assert "BID, FPT, VCB" in r1["answering"]["draft"]

    # Free-form off-topic with Vietnamese diacritic "mưa" (must NOT collide with "mua" = buy in conditional_assessment)
    from src.retrieval_orchestration.conditional_assessment import assessment_request
    assert assessment_request("hôm nay trời mưa quá đi ăn phở bò không") is None
    assert assessment_request("mùa báo cáo quý 3 có ổn không") is None
    assert assessment_request("có nên mua FPT không") is not None
    p2 = FakeNLUProvider({"action": "OUT_OF_SCOPE", "sector": "ALL", "symbol": None})
    eng2 = live_research.LiveResearchService(FakeRetriever(), provider=p2, prices=PriceAnalytics(FakePriceStore()))
    r2 = asyncio.run(eng2.answer("hôm nay trời mưa quá đi ăn phở bò không", str(uuid4()), context=stale_ctx))
    assert r2["reason_code"] == "INTENT_OUT_OF_SCOPE"

    # Free-form casual price question -> Layer 2 LLM rewrites to canonical PRICE -> routed to verified price pipeline
    class UnavailableMarket:
        async def lookup(self, scope, *, previous_pack=None):
            return {"status": "SYSTEM_UNAVAILABLE", "reason_code": "PRICE_UNAVAILABLE", "message": "unavailable"}

    p3 = FakeNLUProvider({"action": "PRICE", "sector": "ALL", "symbol": "VCB"})
    eng3 = live_research.LiveResearchService(
        FakeRetriever(), provider=p3, market=UnavailableMarket(), prices=PriceAnalytics(FakePriceStore(), today=date(2026, 12, 4))
    )
    r3 = asyncio.run(eng3.answer("cho anh coi Vietcombank lúc này đang mức nào rồi em", str(uuid4()), context=stale_ctx))
    assert r3["reason_code"] == "LATEST_STORED_PRICE"
    assert "VCB" in r3["answering"]["draft"]
    assert "49,2" in r3["answering"]["draft"]


def test_recent_company_events_latest_company_data_and_bare_report_label_routing():
    from datetime import date
    from unittest.mock import AsyncMock, patch
    from src.retrieval_orchestration.hybrid_router.decision_engine import DecisionEngine, ScopeResolver, SessionScope
    from src.retrieval_orchestration.web_chat_router import WebChatRouter

    today = date(2026, 12, 9)
    ctx_fpt = {"companies": ["FPT"], "periods": ["CURRENT"], "source_type": "BCTC"}
    resolver = ScopeResolver()

    # 1. "sự kiện fpt gần đây" / typo "sư kiện fpt gần đây" -> NEWS, never Neo4j EVENT_IMPACT graph traversal
    for q in ("sự kiện fpt gần đây", "sư kiện fpt gần đây", "sự kiện mới nhất của FPT"):
        resolved = resolver.resolve(q, SessionScope())
        assert resolved.scope.topic != "EVENT_IMPACT", q
        assert resolved.route_hint != "BOTH", q
        decision = live_research.analyze_live(q, ctx_fpt, today=today)
        assert decision["decision"] == "MARKET_LOOKUP", q
        assert decision["scope"]["source_type"] == "NEWS", q
        assert decision["scope"]["companies"] == ["FPT"], q

    # Impact/incident queries still route to BOTH / EVENT_IMPACT
    impact_resolved = resolver.resolve("sự kiện X ảnh hưởng thế nào đến FPT?", SessionScope())
    assert impact_resolved.route_hint == "BOTH"
    assert impact_resolved.scope.topic == "EVENT_IMPACT"

    # End-to-end LiveResearchService must answer "sự kiện fpt gần đây" via stored news without touching Graph
    class StubPredictor:
        model_version = "stub"
        def predict(self, question):
            return (0.1, 0.9)

    class EmptyRetriever:
        async def retrieve(self, question, scope):
            return {"items": []}

    graph = AsyncMock()
    router = WebChatRouter(lambda: DecisionEngine(StubPredictor()), graph, EmptyRetriever())
    service = live_research.LiveResearchService(EmptyRetriever(), hybrid_router=router)
    with patch("src.retrieval_orchestration.stored_news.latest_news", AsyncMock(return_value={"items": []})):
        res_ev = asyncio.run(service.answer("sự kiện fpt gần đây", str(uuid4()), context=ctx_fpt, today=today))
    assert res_ev["reason_code"] == "NO_STORED_NEWS"
    assert res_ev["scope"]["source_type"] == "NEWS"
    graph.retrieve.assert_not_awaited()

    # 2. "dữ liệu mới nhất về fpt" -> MARKET_ANALYSIS for FPT, never 10-ticker SYSTEM_DATA_COVERAGE
    latest_dec = live_research.analyze_live("dữ liệu mới nhất về fpt", ctx_fpt, today=today)
    assert latest_dec["decision"] == "MARKET_LOOKUP"
    assert latest_dec["scope"]["source_type"] == "MARKET_ANALYSIS"
    assert latest_dec["scope"]["companies"] == ["FPT"]

    # Even if Layer-2 LLM misclassifies a company-specific phrasing as DATA_COVERAGE, never dump global 10-ticker text
    class MisclassifyingNLU:
        async def count_tokens(self, body):
            return 40
        async def generate(self, body):
            return {"payload": {"action": "DATA_COVERAGE", "sector": "ALL", "symbol": None}, "usage": {"total_tokens": 50}}

    class StubMarket:
        def __init__(self):
            self.seen = []
        async def lookup(self, scope, *, previous_pack=None):
            self.seen.append(scope)
            return {"status": "NO_DATA", "reason_code": "NO_MARKET_ANALYSIS_EVIDENCE", "message": "stub"}

    stub_market = StubMarket()
    eng = live_research.LiveResearchService(EmptyRetriever(), provider=MisclassifyingNLU(), market=stub_market)
    res_cov = asyncio.run(eng.answer("dữ liệu FPT có gì đáng chú ý", str(uuid4()), context=ctx_fpt, today=today))
    assert res_cov["reason_code"] != "SYSTEM_DATA_COVERAGE"
    assert stub_market.seen and stub_market.seen[0]["companies"] == ["FPT"]

    # 3. Bare report label ("Báo cáo tài chính (BCTC) & Báo cáo thường niên (BCTN)") -> clarify topic with options
    bare = live_research.analyze_live("Báo cáo tài chính (BCTC) & Báo cáo thường niên (BCTN)", ctx_fpt, today=today)
    assert bare["decision"] == "ASK_CLARIFICATION"
    assert bare["reason_code"] == "MISSING_ANNUAL_TOPIC"
    labels = [opt["label"] for opt in bare["clarification_options"]]
    assert "Doanh thu thuần FPT" in labels
    assert any("BCTN" in lbl for lbl in labels)
    # Clicking the suggested BCTC or BCTN option resolves into SEARCH cleanly
    follow_bctc = live_research.analyze_live("Doanh thu thuần FPT", bare["scope"], today=today)
    assert follow_bctc["decision"] == "SEARCH" and follow_bctc["scope"]["source_type"] == "BCTC"
    follow_bctn = live_research.analyze_live("Chiến lược phát triển của FPT trong BCTN mới nhất", bare["scope"], today=today)
    assert follow_bctn["decision"] == "SEARCH" and follow_bctn["scope"]["source_type"] == "BCTN"


def test_event_queries_route_through_ai_summary_and_bounded_neo4j_involves():
    import hashlib
    import json
    from datetime import date
    from unittest.mock import AsyncMock, patch
    from src.retrieval_orchestration.hybrid_router.decision_engine import DecisionEngine, SessionScope
    from src.retrieval_orchestration.web_chat_router import Neo4jChatRetriever, WebChatRouter

    today = date(2026, 12, 9)
    ctx_fpt = {"companies": ["FPT"], "periods": ["CURRENT"], "source_type": "BCTC"}

    # 1. Plain event query defaults to AI SUMMARY; explicit "liệt kê" stays LIST
    ev_summary = live_research.analyze_live("sự kiện fpt gần đây", ctx_fpt, today=today)
    assert ev_summary["scope"]["_market_request"]["action"] == "SUMMARY"
    ev_list = live_research.analyze_live("liệt kê sự kiện fpt gần đây", ctx_fpt, today=today)
    assert ev_list["scope"]["_market_request"]["action"] == "LIST"

    from src.documents.db_chunking import chunk_document, news_documents

    def make_news_item(doc_id, title, body, published_at, url):
        doc = news_documents([{
            "article_id": doc_id, "source": "fireant", "title": title,
            "content": body, "symbols": ["FPT"], "url": url,
        }])[0]
        chunk = chunk_document(doc)[0]
        cid = str(uuid4())
        return {
            "evidence_id": cid, "chunk_id": cid, "source_id": doc_id, "source_type": "NEWS",
            "title": title, "passage": chunk.text, "source_url": url,
            "source_sha256": "a" * 64, "content_sha256": chunk.content_hash, "source_verified": True,
            "locator": chunk.locator, "score": {"type": "RRF", "value": 1.0},
            "stored_news": {"published_at": published_at, "content_truncated": False},
        }

    doc1, doc2 = str(uuid4()), str(uuid4())
    it1 = make_news_item(
        doc1, "FPT tổ chức ĐHĐCĐ thường niên 2026",
        "FPT thông qua kế hoạch chi trả cổ tức tiền mặt tỷ lệ 20% trong năm 2026 tại đại hội cổ đông.",
        "2026-12-08T09:00:00+07:00", "https://fireant.vn/bai-viet/fpt-1",
    )
    it2 = make_news_item(
        doc2, "FPT ký kết hợp tác AI",
        "FPT ký thỏa thuận hợp tác triển khai nhà máy AI với đối tác chiến lược tại Nhật Bản.",
        "2026-12-07T09:00:00+07:00", "https://fireant.vn/bai-viet/fpt-2",
    )
    # Duplicate chunk for doc1 to ensure fallback deduplicates by article
    it1_dup = make_news_item(
        doc1, "FPT tổ chức ĐHĐCĐ thường niên 2026",
        "Đoạn thứ hai của cùng bài viết ĐHĐCĐ FPT với chi tiết bổ sung về kế hoạch kinh doanh năm mới.",
        "2026-12-08T09:00:00+07:00", "https://fireant.vn/bai-viet/fpt-1",
    )
    pack = {
        "schema_version": "1.1", "query_id": str(uuid4()),
        "corpus_version_id": str(uuid4()), "data_version": {"kind": "INDEX", "id": str(uuid4())},
        "items": [it1, it2, it1_dup], "retrieval_backend": "stored_news_corpus",
    }

    class FakeAIProvider:
        def __init__(self):
            self.calls = 0
        async def count_tokens(self, request):
            return 200
        async def generate(self, request):
            self.calls += 1
            body = json.loads(request["contents"][0]["parts"][0]["text"])
            # Both articles are delivered inside the grounded evidence window
            eids = [item["evidence_id"] for item in body["evidence"]]
            assert it1["evidence_id"] in eids and it2["evidence_id"] in eids
            return {
                "model_version": "gemini-test",
                "usage": {"input_tokens": 200, "output_tokens": 80, "total_tokens": 280},
                "payload": {"claims": [
                    {
                        "text": "FPT thông qua kế hoạch chi trả cổ tức tiền mặt tỷ lệ 20% trong năm 2026.",
                        "evidence_ids": [it1["evidence_id"]],
                        "support_quotes": [{"evidence_id": it1["evidence_id"],
                                            "quote": "FPT thông qua kế hoạch chi trả cổ tức tiền mặt tỷ lệ 20% trong năm 2026"}],
                    },
                    {
                        "text": "FPT ký thỏa thuận hợp tác triển khai nhà máy AI tại Nhật Bản.",
                        "evidence_ids": [it2["evidence_id"]],
                        "support_quotes": [{"evidence_id": it2["evidence_id"],
                                            "quote": "FPT ký thỏa thuận hợp tác triển khai nhà máy AI với đối tác chiến lược tại Nhật Bản."}],
                    },
                ]},
            }

    class EmptyRetriever:
        async def retrieve(self, question, scope):
            return {"items": []}

    ai = FakeAIProvider()
    svc_ai = live_research.LiveResearchService(EmptyRetriever(), provider=ai)
    with patch("src.retrieval_orchestration.stored_news.latest_news", AsyncMock(return_value=pack)):
        res_ai = asyncio.run(svc_ai.answer("sự kiện fpt gần đây", str(uuid4()), context=ctx_fpt, today=today))
    assert ai.calls == 1
    assert res_ai["answering"]["status"] == "DRAFT_READY"
    assert res_ai["answering"]["manifest"]["components"]["gemini"] is True
    assert "cổ tức tiền mặt tỷ lệ 20%" in res_ai["answering"]["draft"]
    assert "nhà máy AI" in res_ai["answering"]["draft"]

    # When AI provider is unavailable, fallback returns 2 deduplicated articles (not 3 duplicate chunks)
    svc_no_ai = live_research.LiveResearchService(EmptyRetriever(), provider=None)
    with patch("src.retrieval_orchestration.stored_news.latest_news", AsyncMock(return_value=pack)):
        res_fb = asyncio.run(svc_no_ai.answer("sự kiện fpt gần đây", str(uuid4()), context=ctx_fpt, today=today))
    assert res_fb["answering"]["status"] == "DRAFT_READY"
    assert res_fb["answering"]["reason_code"] == "STORED_NEWS_SUMMARY_FALLBACK"
    assert len(res_fb["answering"]["citations"]) == 2

    # 2. Neo4jChatRetriever bounds large INVOLVES event graphs instead of failing with GRAPH_RESULT_TRUNCATED
    class ManyEventsViewer:
        def versions(self):
            return [{"graph_version_id": "g-ev", "status": "READY", "corpus_id": "cid", "index_version_id": "iid"}]
        def entities(self, gid, q, etype, limit):
            return [{"id": "cmp-fpt", "type": "Company", "label": "FPT", "aliases": ["FPT"], "attributes": {"symbol": "FPT"}}], False
        def neighborhood(self, gid, root, **kw):
            assert kw["relation_types"] == ["INVOLVES"]
            edges = [{
                "relation_id": f"ev-{i:03d}", "subject_id": f"event-{i:03d}", "object_id": "cmp-fpt",
                "relation_type": "INVOLVES", "reviewer": "qa", "reviewed_at": "2026-12-01",
                "as_of": f"2026-11-{(i % 28) + 1:02d}", "attributes": {}, "evidence": [{"chunk_id": str(uuid4())}],
            } for i in range(40)]
            return edges, True  # truncated=True would crash non-event relations, must be bounded for INVOLVES
        def nodes(self, gid, ids):
            out = {"cmp-fpt": {"id": "cmp-fpt", "type": "Company", "label": "FPT", "aliases": ["FPT"], "attributes": {"symbol": "FPT"}}}
            for i in range(40):
                out[f"event-{i:03d}"] = {"id": f"event-{i:03d}", "type": "Event", "label": f"Sự kiện {i}", "aliases": [], "attributes": {}}
            return out

    graph_ret = Neo4jChatRetriever(None, lambda: ManyEventsViewer())
    ev_facts = graph_ret._query(SessionScope(companies=("FPT",), periods=("LATEST_AVAILABLE_PERIOD",), relation_types=["INVOLVES"]), "cid", "iid")
    assert len(ev_facts) == 15
    assert ev_facts[0]["event_date"] >= ev_facts[-1]["event_date"]

    # 3. WebChatRouter narrows resolve_event_entities to INVOLVES and falls back to NEWS (not BCTC) when graph has no events
    class StubPredictor:
        model_version = "stub"
        def predict(self, question):
            return (0.9, 0.9)

    seen_graph_scopes = []
    seen_content_scopes = []

    class CaptureGraph:
        async def retrieve(self, scope):
            seen_graph_scopes.append(scope)
            return {"items": []}, []

    class CaptureContent:
        async def retrieve(self, question, scope):
            seen_content_scopes.append(scope)
            return {"items": []}

    router = WebChatRouter(lambda: DecisionEngine(StubPredictor()), CaptureGraph(), CaptureContent())
    from src.b1_answering.core.policy import Budget, Limits
    limits = Limits.load()
    asyncio.run(router.answer("sự kiện X ảnh hưởng thế nào đến FPT?", {}, provider=None, limits=limits, budget=Budget(limits)))
    assert seen_graph_scopes and seen_graph_scopes[0].relation_types == ["INVOLVES"]
    assert seen_content_scopes and seen_content_scopes[0]["source_type"] == "NEWS"







