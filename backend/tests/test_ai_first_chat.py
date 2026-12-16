"""Tests for AI-first routing, multi-source collection, and analyst synthesis."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import hashlib
import json
import uuid

from src.b1_answering.core.policy import Limits
from src.b1_answering.evidence.citations import prepare_evidence
from src.b1_answering.evidence.market_contract import feed_pack
from src.b1_answering.providers.gemini import GeminiError
from src.documents.db_chunking import CHUNKER_VERSION
from src.retrieval_orchestration.chat_logic import append_turn, new_document
from src.retrieval_orchestration.conversation_summary import saved_evidence, summarize_session
from src.retrieval_orchestration.live_research import LiveResearchService, render_live_response


CORPUS_ID = str(uuid.uuid4())
INDEX_ID = str(uuid.uuid4())


def _make_corpus_item(source_table: str, source_type: str, title: str, text: str, symbol: str = "FPT", period: str = "2025") -> dict:
    cid = str(uuid.uuid4())
    did = str(uuid.uuid4())
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    source_sha = hashlib.sha256((title + text).encode("utf-8")).hexdigest()
    loc = {
        "symbol": symbol,
        "section": "Báo cáo đã kiểm chứng",
        "doc_type": "ANNUAL_REPORT" if source_type == "BCTN" else ("FINANCIAL_STATEMENT" if source_type == "BCTC" else source_type),
        "row_keys": ["row_1"],
        "source_id": str(uuid.uuid4()),
        "source_table": source_table,
        "period_code": f"{period}-YEAR" if source_type == "BCTC" else period,
        "reporting_year": period,
        "reconstruction": {
            "row_start": 0,
            "row_end": 2,
            "char_start": 0,
            "char_end": len(text),
            "max_words": 200,
            "chunk_index": 0,
            "document_id": str(uuid.uuid4()),
            "content_hash": content_hash,
            "section_index": 0,
            "schema_version": "source-locator-v2",
            "chunker_version": "db-financial-v3" if source_table == "financial_reports" else CHUNKER_VERSION,
            "source_chunk_id": str(uuid.uuid4()),
            "source_view_sha256": source_sha,
        },
    }
    return {
        "evidence_id": cid,
        "chunk_id": cid,
        "source_id": did,
        "source_type": source_type,
        "title": title,
        "passage": text,
        "source_url": "https://static2.vietstock.vn/data/HOSE/2025/BCTN/VN/FPT_BCTN_2025.pdf",
        "source_sha256": source_sha,
        "content_sha256": content_hash,
        "source_verified": True,
        "locator": loc,
        "score": {"type": "RRF", "value": 1.0},
    }


class StubRetriever:
    def __init__(self):
        self.corpus_version_id = CORPUS_ID
        self.pool = None
        self.bctn_item = _make_corpus_item(
            "annual_reports",
            "BCTN",
            "FPT — Báo cáo thường niên 2025",
            "BCTN FPT 2025 | Cơ cấu doanh thu theo khối\nKhối Công nghệ đóng góp 62% doanh thu thuần, Khối Viễn thông đóng góp 28%, Khối Giáo dục & Đầu tư đóng góp 10%.",
        )
        self.profile_item = _make_corpus_item(
            "companies",
            "COMPANY_PROFILE",
            "Hồ sơ doanh nghiệp FPT",
            "Công ty Cổ phần FPT (FPT) niêm yết trên HOSE, tập đoàn công nghệ hàng đầu Việt Nam.",
        )

    async def _corpus(self):
        return {"index_version_id": INDEX_ID}

    async def retrieve(self, question, scope):
        st = scope.get("source_type")
        items = [self.profile_item] if st == "COMPANY_PROFILE" else [self.bctn_item]
        return {
            "schema_version": "1.1",
            "query_id": str(uuid.uuid4()),
            "corpus_version_id": CORPUS_ID,
            "data_version": {"kind": "INDEX", "id": INDEX_ID},
            "items": items,
            "retrieval_backend": "hybrid",
        }


class StubMarket:
    trend_reader = None
    health_reader = None
    screening_health_reader = None

    async def lookup(self, scope, previous_pack=None):
        now_iso = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc).isoformat()
        pack = feed_pack(
            [
                {
                    "kind": "PRICE",
                    "provider": "vnstock_js_vci",
                    "symbol": "FPT",
                    "observed_at": now_iso,
                    "trading_day": "2026-12-09",
                    "price_vnd": "47400",
                }
            ]
        )
        if scope.get("source_type") == "PRICE":
            return {
                "status": "PRICE_READY",
                "reason_code": "PRICE_READY",
                "draft": "Giá FPT ngày 09/12/2026: 47,400 VND.",
                "message": "Đã lấy giá hiện tại.",
                "evidence_pack": pack,
            }
        return {"status": "EVIDENCE_READY", "reason_code": "MARKET_ANALYSIS_READY", "evidence_pack": pack}


class StubGraphRetriever:
    def __init__(self, retriever, *, raise_limit=False):
        self.retriever = retriever
        self.raise_limit = raise_limit

    async def retrieve(self, scope):
        if self.raise_limit:
            from src.retrieval_orchestration.web_chat_router import GraphChatError

            raise GraphChatError("GRAPH_EVIDENCE_LIMIT")
        return {"items": [self.retriever.bctn_item]}, [
            {
                "relation_type": "HOLDS_ROLE",
                "subject": "Trương Gia Bình",
                "object": "FPT",
                "position": "Chủ tịch HĐQT",
                "source_report_year": 2025,
                "evidence_ids": [self.retriever.bctn_item["evidence_id"]],
            }
        ]

    async def _earlier_corpora(self, cid):
        return frozenset()

    def _query(self, scope, cid, iid, earlier):
        return [
            {
                "relation_type": "HOLDS_ROLE",
                "subject": "Trương Gia Bình",
                "object": "FPT",
                "position": "Chủ tịch HĐQT",
                "source_report_year": 2025,
                "evidence_ids": [],
            },
            {
                "relation_type": "HOLDS_ROLE",
                "subject": "Nguyễn Văn Khoa",
                "object": "FPT",
                "position": "Tổng Giám đốc",
                "source_report_year": 2025,
                "evidence_ids": [],
            },
        ]


class StubHybridRouter:
    def __init__(self, graph_retriever):
        self.graph_retriever = graph_retriever


class MockAIProvider:
    def __init__(self, limits: Limits, responses: list[dict]):
        self.limits = limits
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def count_tokens(self, request):
        return 350

    async def generate(self, request):
        self.calls.append(request)
        if not self.responses:
            raise GeminiError("GEMINI_UNAVAILABLE")
        payload = self.responses.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return {
            "payload": payload,
            "usage": {"input_tokens": 350, "output_tokens": 220, "total_tokens": 570},
            "model_version": "gemini-3.5-flash-lite",
        }


def test_ai_first_handles_segment_and_broad_revenue_without_clarification_block():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(
        limits,
        [
            {
                "intent": "SEGMENT_OR_REPORT",
                "companies": ["FPT"],
                "periods": ["2025"],
                "sources": ["BCTN", "COMPANY_PROFILE"],
                "metric_focus": "REVENUE",
                "bctn_query": "cơ cấu doanh thu theo khối công nghệ viễn thông giáo dục",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "### Cơ cấu doanh thu FPT năm 2025\n"
                    "Năm 2025, doanh thu thuần của **FPT** đến từ 3 trụ cột chính [S1]:\n\n"
                    "| Mảng hoạt động | Tỷ trọng đóng góp |\n"
                    "| --- | --- |\n"
                    "| Khối Công nghệ | 62% [S1] |\n"
                    "| Khối Viễn thông | 28% [S1] |\n"
                    "| Khối Giáo dục & Đầu tư | 10% [S1] |\n\n"
                    "FPT hiện là tập đoàn công nghệ niêm yết trên sàn HOSE [S2]."
                ),
                "cited_sources": ["S1", "S2"],
            },
        ],
    )
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    res = asyncio.run(
        service.answer(
            "doanh thu fpt 2025 đến từ mảng nào",
            "sess-1",
            today=date(2026, 12, 9),
        )
    )
    assert res["status"] == "EVIDENCE_READY"
    assert res["answering"]["status"] == "DRAFT_READY"
    assert res["answering"]["manifest"]["response_mode"] == "AI_ANALYST"
    assert res["answering"]["manifest"]["components"]["gemini"] is True
    rendered = render_live_response(res)
    assert "[1]" in rendered and "[2]" in rendered
    assert "[S1]" not in rendered
    assert "Khối Công nghệ" in rendered
    assert len(res["answering"]["citations"]) == 2
    assert prepare_evidence(res["evidence_pack"])
    assert saved_evidence(res)


def test_ai_first_contextual_followup_co_nhung_ai_and_graph_limit_resilience():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(
        limits,
        [
            # Turn 1: cơ cấu tổ chức FPT
            {
                "intent": "ORG_AND_GRAPH",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["GRAPH", "BCTN"],
                "metric_focus": "ALL",
                "bctn_query": "cơ cấu tổ chức hội đồng quản trị ban điều hành",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": "Cơ cấu tổ chức FPT gồm HĐQT, Ban điều hành và các khối Công nghệ, Viễn thông, Giáo dục [S1].",
                "cited_sources": ["S1"],
            },
            # Turn 2: "có những ai" (even if LLM accidentally guessed SYSTEM_META, guard overrides to ORG_AND_GRAPH!)
            {
                "intent": "SYSTEM_META",
                "companies": [],
                "periods": [],
                "sources": [],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "Ban lãnh đạo chủ chốt của **FPT** gồm:\n"
                    "- **Trương Gia Bình** — Chủ tịch HĐQT\n"
                    "- **Nguyễn Văn Khoa** — Tổng Giám đốc [S1]"
                ),
                "cited_sources": ["S1"],
            },
        ],
    )
    # Also simulate Neo4j hitting GRAPH_EVIDENCE_LIMIT (>30 chunks) to prove graceful fact fallback!
    graph_ret = StubGraphRetriever(retriever, raise_limit=True)
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        hybrid_router=StubHybridRouter(graph_ret),
        ai_first=True,
    )
    owner = str(uuid.uuid4())
    doc = new_document(owner, str(uuid.uuid4()))
    doc["metadata"]["execution_mode"] = "LIVE"
    doc = asyncio.run(append_turn(doc, "cơ cấu tổ chức FPT", service))
    doc = asyncio.run(append_turn(doc, "có những ai", service))

    second_reply = doc["messages"][-1]["content"]
    second_res = doc["messages"][-1]["result"]
    assert "Trương Gia Bình" in second_reply
    assert "Nguyễn Văn Khoa" in second_reply
    assert second_res["scope"]["companies"] == ["FPT"]
    assert "_recent_messages" not in doc["metadata"]["live_context"]

    # Session summary & source reference after AI_ANALYST turns must validate cleanly
    summary_res = summarize_session(doc)
    assert summary_res["answering"]["status"] == "DRAFT_READY"


def test_ai_first_bundles_market_and_corpus_sources_for_price_analysis():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(
        limits,
        [
            {
                "intent": "PRICE_AND_TECHNICAL",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["PRICE_AND_INDICATORS", "COMPANY_PROFILE"],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "**FPT** hiện giao dịch ở mức **47.400 VND** (ngày 09/12/2026) [S1], "
                    "thuộc nhóm doanh nghiệp công nghệ đầu ngành trên sàn HOSE [S2]."
                ),
                "cited_sources": ["S1", "S2"],
            },
        ],
    )
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    res = asyncio.run(service.answer("Giá FPT hiện tại", "sess-price", today=date(2026, 12, 9)))
    assert res["status"] == "EVIDENCE_READY"
    assert res["evidence_pack"]["schema_version"] == "1.3"
    assert len(res["answering"]["citations"]) == 2
    assert prepare_evidence(res["evidence_pack"])


def test_ai_first_falls_back_cleanly_when_provider_unavailable():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(limits, [GeminiError("GEMINI_UNAVAILABLE")])
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    res = asyncio.run(service.answer("Giá FPT hiện tại", "sess-fallback", today=date(2026, 12, 9)))
    assert res["status"] == "EVIDENCE_READY"
    assert "47,400 VND" in res["answering"]["draft"]


def test_source_reference_followup_works_after_ai_analyst_turn():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(
        limits,
        [
            {
                "intent": "COMPANY_OVERVIEW",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["COMPANY_PROFILE", "BCTN"],
                "metric_focus": "ALL",
                "bctn_query": "tổng quan FPT",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": "**FPT** là tập đoàn công nghệ hàng đầu với 3 khối Công nghệ, Viễn thông và Giáo dục [S1] [S2].",
                "cited_sources": ["S1", "S2"],
            },
        ],
    )
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    owner = str(uuid.uuid4())
    doc = new_document(owner, str(uuid.uuid4()))
    doc["metadata"]["execution_mode"] = "LIVE"
    doc = asyncio.run(append_turn(doc, "Tóm tắt FPT và các doanh thu của FPT đến từ mảng nào", service))
    doc = asyncio.run(append_turn(doc, "xem nguồn câu vừa rồi", service))
    ref_res = doc["messages"][-1]["result"]
    assert ref_res["reason_code"] == "SOURCE_REFERENCE"
    assert ref_res["answering"]["status"] == "DRAFT_READY"
    assert "[1]" in doc["messages"][-1]["content"]


def test_ai_first_neutral_investment_evaluation_and_general_investing_never_blocked():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(
        limits,
        [
            # Case 1: "có nên mua FPT lúc này không?" -> even if LLM tried OUT_OF_SCOPE/INVESTMENT_ADVICE, coerced to INVESTMENT_EVALUATION!
            {
                "intent": "OUT_OF_SCOPE",
                "companies": ["FPT"],
                "periods": [],
                "sources": [],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "INVESTMENT_ADVICE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "FinMind đứng ở góc nhìn dữ liệu trung lập để cung cấp bức tranh 2 chiều từ dữ liệu đã xác minh thay vì ra lệnh mua/bán một chiều:\n\n"
                    "- **Luận điểm tích cực:** FPT là doanh nghiệp công nghệ đầu ngành trên HOSE với mảng Công nghệ chiếm 62% doanh thu [S2] [S3].\n"
                    "- **Yếu tố cần theo dõi:** Giá hiện tại ở mức **47.400 VND** (09/12/2026) [S1], nhà đầu tư cần cân nhắc khẩu vị dài hạn hay ngắn hạn."
                ),
                "cited_sources": ["S1", "S2", "S3"],
            },
            # Case 2: "tôi muốn đầu tư chứng khoán" (no ticker) -> coerced from CLARIFY/OUT_OF_SCOPE to INVESTMENT_EVALUATION overview!
            {
                "intent": "CLARIFY",
                "companies": [],
                "periods": [],
                "sources": [],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "Bạn muốn xem mã nào?",
            },
            {
                "answer_markdown": (
                    "### Tổng quan danh mục đầu tư trên FinMind\n"
                    "Dữ liệu đã kiểm chứng trong Database của FinMind bao phủ 2 nhóm ngành trụ cột:\n"
                    "- **Nhóm Ngân hàng (5 mã):** BID, CTG, MBB, TCB, VCB.\n"
                    "- **Nhóm Công nghệ - Viễn thông (5 mã):** FPT, CMG, ELC, ITD, ICT."
                ),
                "cited_sources": [],
            },
        ],
    )
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    buy_res = asyncio.run(service.answer("có nên mua FPT lúc này không?", "sess-buy", today=date(2026, 12, 9)))
    assert buy_res["status"] == "EVIDENCE_READY"
    assert buy_res["status"] != "UNSUPPORTED"
    assert buy_res["intent"]["label"] == "INVESTMENT_EVALUATION"
    assert "trung lập" in buy_res["answering"]["draft"]
    assert "[1]" in buy_res["answering"]["draft"]

    gen_res = asyncio.run(service.answer("tôi muốn đầu tư chứng khoán", "sess-inv", today=date(2026, 12, 9)))
    assert gen_res["status"] == "EVIDENCE_READY"
    assert gen_res["intent"]["label"] == "INVESTMENT_EVALUATION"
    assert "Tổng quan danh mục" in gen_res["answering"]["draft"]


def test_prompt_token_optimization_compacts_bctc_and_caps_sources_while_preserving_ui_passage():
    from src.retrieval_orchestration.ai_orchestrator import (
        MAX_BCTC_PROMPT_CHARS,
        MAX_PROMPT_PASSAGE_CHARS,
        MAX_PROMPT_SOURCES,
        _compact_prompt_passage,
        _select_diverse_sources,
    )

    bloated_bctc_text = (
        "Công ty Cổ phần FPT (FPT) | Báo cáo Kết quả HĐKD | năm 2025\n"
        + "\n".join(f"ISB{i} (ISB{i}): 0.00 triệu VND" for i in range(1, 35))
        + "\nDoanh thu thuần (NET_REVENUE): 70,112,825.10 triệu VND\n"
        + "Lợi nhuận sau thuế (PROFIT_AFTER_TAX): 11,232,340.00 triệu VND"
    )
    bctc_item = _make_corpus_item("financial_reports", "BCTC", "BCTC FPT 2025", bloated_bctc_text)
    original_hash = bctc_item["content_sha256"]

    compact = _compact_prompt_passage(bctc_item, has_bctc_digest=True)
    assert "ISB1" not in compact
    assert "NET_REVENUE" in compact
    assert len(compact) <= MAX_BCTC_PROMPT_CHARS
    # Original evidence item passage & hash for UI EvidencePanel [1] stay 100% untouched!
    assert "ISB1" in bctc_item["passage"]
    assert hashlib.sha256(bctc_item["passage"].encode("utf-8")).hexdigest() == original_hash

    long_bctn = _make_corpus_item("annual_reports", "BCTN", "BCTN FPT 2025", "A" * 4000)
    assert len(_compact_prompt_passage(long_bctn, has_bctc_digest=True)) == MAX_PROMPT_PASSAGE_CHARS

    many_items = [
        _make_corpus_item("annual_reports", "BCTN", f"BCTN #{i}", f"Nội dung {i}")
        for i in range(14)
    ]
    selected = _select_diverse_sources(many_items)
    assert len(selected) == MAX_PROMPT_SOURCES


def test_short_question_concise_depth_strips_unrequested_sources_and_anchors_chi_tiet_hon_followup():
    limits = Limits.load()
    retriever = StubRetriever()

    class RecordingMarket(StubMarket):
        def __init__(self):
            self.seen_scopes: list[dict] = []

        async def lookup(self, scope, previous_pack=None):
            self.seen_scopes.append(dict(scope))
            return await super().lookup(scope, previous_pack=previous_pack)

    market = RecordingMarket()
    provider = MockAIProvider(
        limits,
        [
            # Turn 1: "Giá FPT hiện tại" -> even if LLM tried to over-request NEWS & FINANCIAL_HEALTH with STANDARD depth,
            # deterministic calibration forces CONCISE + pure PRICE quote lookup!
            {
                "intent": "PRICE_AND_TECHNICAL",
                "response_depth": "STANDARD",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["PRICE_AND_INDICATORS", "NEWS", "FINANCIAL_HEALTH"],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "**FPT** hiện giao dịch ở mức **47.400 VND** (ngày 09/12/2026) [S1] [Financial Digest].\n"
                    "*Gõ \"chi tiết hơn\" nếu bạn muốn xem phân tích kỹ thuật.*"
                ),
                "cited_sources": ["S1"],
            },
            # Turn 2: "chi tiết hơn" -> even if LLM drifted back to FINANCIAL_DEEP, anchor keeps PRICE_AND_TECHNICAL + DEEP!
            {
                "intent": "FINANCIAL_DEEP",
                "response_depth": "STANDARD",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["BCTC_DB"],
                "metric_focus": "PROFIT",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "### Phân tích chi tiết giá & xu hướng FPT\n"
                    "Giá hiện tại **47.400 VND** [S1], kết hợp diễn biến xu hướng ngắn - trung - dài hạn."
                ),
                "cited_sources": ["S1"],
            },
            # Turn 3: "mã ngành nào ngon" while active_companies=['FPT'] -> MUST NOT inherit FPT!
            {
                "intent": "FINANCIAL_DEEP",
                "response_depth": "STANDARD",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["BCTC_DB"],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            },
            {
                "answer_markdown": (
                    "### So sánh 2 nhóm ngành trong Database FinMind\n"
                    "- **Nhóm Ngân hàng (VCB, BID, CTG, TCB, MBB)** và **Nhóm Công nghệ (FPT, CMG, ELC, ITD, ICT)**."
                ),
                "cited_sources": [],
            },
        ],
    )
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=market,
        ai_first=True,
    )
    owner = str(uuid.uuid4())
    doc = new_document(owner, str(uuid.uuid4()))
    doc["metadata"]["execution_mode"] = "LIVE"
    # Pre-seed an older BCTC turn in history to test that "chi tiết hơn" after price does NOT drift back to BCTC
    doc["messages"].append({"role": "user", "content": "lợi nhuận của fpt"})
    doc["messages"].append({"role": "assistant", "content": "Lợi nhuận sau thuế FPT đạt 11.232 tỷ VND."})
    doc["metadata"]["live_context"] = {"companies": ["FPT"], "source_type": "BCTC"}

    # Turn 1: Short price question -> trailing *Gõ "chi tiết hơn"...* stripped, replaced by clickable result.suggestions pill!
    doc = asyncio.run(append_turn(doc, "Giá FPT hiện tại", service))
    t1_reply = doc["messages"][-1]["content"]
    t1_res = doc["messages"][-1]["result"]
    t1_synth_req = json.loads(provider.calls[1]["contents"][0]["parts"][0]["text"])
    assert t1_synth_req["response_depth"] == "CONCISE"
    assert market.seen_scopes[0]["source_type"] == "PRICE"
    assert "[Financial Digest]" not in t1_reply
    assert 'Gõ "chi tiết hơn"' not in t1_reply
    assert "[1]" in t1_reply
    assert t1_res["suggestions"][0]["id"] == "detail"
    assert t1_res["suggestions"][0]["reply"] == "Chi tiết hơn"

    # Turn 2: "chi tiết hơn" stays on PRICE_AND_TECHNICAL with DEEP depth and offers complementary next-step pills!
    doc = asyncio.run(append_turn(doc, "chi tiết hơn", service))
    t2_res = doc["messages"][-1]["result"]
    t2_synth_req = json.loads(provider.calls[3]["contents"][0]["parts"][0]["text"])
    assert t2_res["intent"]["label"] == "PRICE_AND_TECHNICAL"
    assert t2_synth_req["response_depth"] == "DEEP"
    assert market.seen_scopes[1]["source_type"] == "MARKET_ANALYSIS"
    assert all(s["id"] != "detail" for s in t2_res["suggestions"])

    # Turn 3: "mã ngành nào ngon" drops stale ['FPT'] and routes to market-wide INVESTMENT_EVALUATION!
    doc = asyncio.run(append_turn(doc, "mã ngành nào ngon", service))
    t3_res = doc["messages"][-1]["result"]
    t3_synth_req = json.loads(provider.calls[5]["contents"][0]["parts"][0]["text"])
    assert t3_res["intent"]["label"] == "INVESTMENT_EVALUATION"
    assert t3_synth_req["companies"] == []


def test_zero_token_fast_path_for_english_how_are_you_gibberish_and_trivial_math():
    limits = Limits.load()
    retriever = StubRetriever()
    provider = MockAIProvider(limits, [])
    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        market=StubMarket(),
        ai_first=True,
    )
    r_how = asyncio.run(service.answer("how are you to day", "sess-st", today=date(2026, 12, 9)))
    assert r_how["status"] == "GREETING"

    r_gib = asyncio.run(service.answer("suighsfhdfg", "sess-st", today=date(2026, 12, 9)))
    assert r_gib["reason_code"] == "UNRECOGNIZED_QUESTION"

    r_math = asyncio.run(service.answer("1+1 =", "sess-st", today=date(2026, 12, 9)))
    assert r_math["status"] == "UNSUPPORTED"
    # Zero LLM tokens spent on all three!
    assert len(provider.calls) == 0


def test_chi_tiet_ho_typo_inherits_profit_focus_and_fair_digest_never_drops_second_period():
    from src.retrieval_orchestration.ai_orchestrator import _join_digests_fairly, plan_turn_with_ai
    from src.b1_answering.core.policy import Budget

    block_q2 = "=== BẢNG TỔNG HỢP BCTC ĐÃ KIỂM TRA: FPT · Kỳ 2026-Q2 ===\n" + ("Dòng chỉ tiêu Q2\n" * 350)
    block_2025 = (
        "=== BẢNG TỔNG HỢP BCTC ĐÃ KIỂM TRA: FPT · Kỳ 2025-YEAR ===\n"
        "  - Doanh thu thuần (NET_REVENUE): 70.112,83 tỷ VND | +11,56% YoY\n"
        "  - Lợi nhuận gộp (GROSS_PROFIT): 25.888,53 tỷ VND | +9,24% YoY"
    )
    joined = _join_digests_fairly([block_q2, block_2025], max_chars=5500)
    assert "Kỳ 2026-Q2" in joined
    assert "Kỳ 2025-YEAR" in joined
    assert "70.112,83 tỷ VND" in joined
    assert "25.888,53 tỷ VND" in joined

    limits = Limits.load()
    provider = MockAIProvider(
        limits,
        [
            {
                "intent": "FINANCIAL_DEEP",
                "response_depth": "STANDARD",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["BCTC_DB"],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            }
        ],
    )
    plan = asyncio.run(
        plan_turn_with_ai(
            "chi tiết hơ",
            {
                "companies": ["FPT"],
                "source_type": "BCTC",
                "_recent_messages": [
                    {"role": "user", "content": "vậy lời nhuận của fpt là bao nhiêu"},
                    {"role": "assistant", "content": "Kết quả kinh doanh của FPT..."},
                ],
            },
            provider=provider,
            limits=limits,
            budget=Budget(limits),
            today=date(2026, 12, 10),
            trace=[],
        )
    )
    assert plan is not None
    assert plan["intent"] == "FINANCIAL_DEEP"
    assert plan["response_depth"] == "DEEP"
    assert plan["metric_focus"] == "PROFIT"


def test_double_escaped_newlines_in_llm_json_table_are_unescaped_cleanly():
    from src.retrieval_orchestration.ai_orchestrator import _rebind_source_citations

    item = _make_corpus_item("financial_reports", "BCTC", "BCTC FPT 2025", "Doanh thu thuần: 70.112,83 tỷ VND")
    double_escaped = (
        "Mô hình kinh doanh FPT gồm 3 khối [S1].\\n\\n"
        "| Chỉ tiêu | Năm 2025 |\\n| :--- | :--- |\\n| Doanh thu thuần | 70.112,83 tỷ VND [S1] |"
    )
    rendered, citations = _rebind_source_citations(double_escaped, ["S1"], {"S1": item})
    assert "\\n" not in rendered
    assert "\n| Chỉ tiêu | Năm 2025 |\n| :--- | :--- |\n" in rendered
    assert len(citations) == 1


def test_shareholder_query_never_misroutes_to_price_and_collects_owns_shares_facts():
    from src.b1_answering.core.policy import Budget
    from src.retrieval_orchestration.ai_orchestrator import _collect_graph_bundle, plan_turn_with_ai

    limits = Limits.load()
    provider = MockAIProvider(
        limits,
        [
            {
                "intent": "PRICE_AND_TECHNICAL",
                "response_depth": "CONCISE",
                "companies": ["FPT"],
                "periods": [],
                "sources": ["PRICE_AND_INDICATORS"],
                "metric_focus": "ALL",
                "bctn_query": "",
                "news_query": "",
                "person_name": "",
                "out_of_scope_kind": "NONE",
                "clarify_question": "",
            }
        ],
    )
    plan = asyncio.run(
        plan_turn_with_ai(
            "cổ đông của fpt thì sao",
            {"companies": ["BID"], "source_type": "MARKET_ANALYSIS"},
            provider=provider,
            limits=limits,
            budget=Budget(limits),
            today=date(2026, 12, 16),
            trace=[],
        )
    )
    assert plan is not None
    assert plan["intent"] == "ORG_AND_GRAPH"
    assert plan["companies"] == ["FPT"]
    assert set(plan["sources"]) == {"GRAPH", "BCTN"}

    retriever = StubRetriever()

    class ShareholderGraphRetriever(StubGraphRetriever):
        async def retrieve(self, scope):
            return {"items": [self.retriever.bctn_item]}, [
                {
                    "relation_type": "OWNS_SHARES",
                    "subject": "Trương Gia Bình",
                    "object": "Công ty Cổ phần FPT",
                    "event_date": "2026-11-23",
                    "evidence_ids": [self.retriever.bctn_item["evidence_id"]],
                },
                {
                    "relation_type": "COOPERATES_WITH",
                    "subject": "Công ty Cổ phần FPT",
                    "object": "Tập đoàn NVIDIA",
                    "event_date": "2024-04-23",
                    "evidence_ids": [],
                },
            ]

    service = LiveResearchService(
        retriever,
        provider=provider,
        limits=limits,
        hybrid_router=StubHybridRouter(ShareholderGraphRetriever(retriever)),
        ai_first=True,
    )
    _, lines = asyncio.run(_collect_graph_bundle(service, ["FPT"], ""))
    joined = "\n".join(lines)
    assert "Cổ đông / Sở hữu cổ phần: Trương Gia Bình sở hữu cổ phần tại Công ty Cổ phần FPT" in joined
    assert "Hợp tác chiến lược: Công ty Cổ phần FPT hợp tác với Tập đoàn NVIDIA" in joined







