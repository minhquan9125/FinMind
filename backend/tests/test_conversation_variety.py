"""Unit and pipeline tests for small talk, slang normalization, compound queries, and suggestions."""
from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from src.retrieval_orchestration import live_research
from src.retrieval_orchestration.compound_questions import merge_compound, split_compound
from src.retrieval_orchestration.input_normalization import normalize_user_text, registered_symbols
from src.retrieval_orchestration.price_analytics import PriceAnalytics
from src.retrieval_orchestration.retrieval_flow.intent import TICKERS, _fold
from src.retrieval_orchestration.small_talk import (
    classify_small_talk,
    small_talk_reply,
    strip_leading_courtesy,
)
from src.retrieval_orchestration.system_help import classify_system_question


def _make_fake_engine():
    class FakeRetriever:
        async def corpus_companies(self):
            return ["BID", "FPT", "VCB"]

    class FakePriceStore:
        async def symbols(self):
            return {"BID", "FPT", "VCB"}

        async def bars(self, symbol, start, end):
            close = Decimal("46.15") if symbol == "FPT" else Decimal("49.55")
            return [{
                "date": date(2026, 12, 3),
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": 1_500_000,
            }]

    class UnavailableMarket:
        async def lookup(self, scope, *, previous_pack=None):
            return {"status": "SYSTEM_UNAVAILABLE", "reason_code": "PRICE_UNAVAILABLE", "message": "unavailable"}

    return live_research.LiveResearchService(
        retriever=FakeRetriever(),
        market=UnavailableMarket(),
        prices=PriceAnalytics(FakePriceStore(), today=date(2026, 12, 4)),
    )


@pytest.mark.parametrize(
    "kind,text",
    [
        ("GREETING", "xin chào bạn ơi"),
        ("GREETING", "hello bot"),
        ("GREETING", "chào buổi sáng nhé"),
        ("GREETING", "alo finmind"),
        ("THANKS", "cảm ơn nhiều nha"),
        ("THANKS", "tks"),
        ("THANKS", "thank you ad"),
        ("THANKS", "cam on vi da giup"),
        ("GOODBYE", "bye nhé"),
        ("GOODBYE", "tạm biệt bạn"),
        ("GOODBYE", "bai bai nha"),
        ("GOODBYE", "hẹn gặp lại"),
        ("ACK", "oke"),
        ("ACK", "uh"),
        ("ACK", "được rồi ạ"),
        ("ACK", "okela nhé"),
        ("PRAISE", "hay quá"),
        ("PRAISE", "bạn giỏi quá :)"),
        ("PRAISE", "tuyệt vời"),
        ("PRAISE", "good job"),
        ("COMPLAINT", "sai rồi"),
        ("COMPLAINT", "trả lời sai"),
        ("COMPLAINT", "không đúng ạ"),
        ("COMPLAINT", "chán quá"),
        ("IDENTITY", "bạn tên gì"),
        ("IDENTITY", "ai tạo ra bạn"),
        ("IDENTITY", "bạn là người hay máy"),
        ("IDENTITY", "bạn có phải ai không"),
        ("HOW_ARE_YOU", "bạn khỏe không"),
        ("HOW_ARE_YOU", "khỏe không bot"),
        ("HOW_ARE_YOU", "dạo này bạn thế nào"),
        ("HOW_ARE_YOU", "how are you"),
        ("LAUGH", "hahaha"),
        ("LAUGH", "hihi"),
        ("LAUGH", "kaka"),
        ("LAUGH", "=))"),
    ],
)
def test_small_talk_variants_across_all_kinds(kind, text):
    engine = _make_fake_engine()
    ctx = {"companies": ["FPT"], "source_type": "PRICE"}
    res = asyncio.run(engine.answer(text, str(uuid4()), context=ctx, today=date(2026, 12, 4)))
    assert res["status"] == "GREETING"
    assert res["reason_code"] == ("GREETING" if kind == "GREETING" else f"SMALL_TALK_{kind}")
    assert res["message"].strip()
    assert res["scope"] == ctx
    assert isinstance(res["suggestions"], list) and len(res["suggestions"]) <= 3
    for item in res["suggestions"]:
        assert set(item.keys()) == {"id", "label", "reply"}
        assert item["id"] and item["label"].strip() and item["reply"].strip()


def test_small_talk_suggestions_follow_single_company_context():
    ctx = {"companies": ["FPT"]}
    res = small_talk_reply("xin chào", "sess-1", ctx)
    assert res is not None
    assert any("FPT" in s["label"] and "FPT" in s["reply"] for s in res["suggestions"])
    bye = small_talk_reply("bye nhé", "sess-1", ctx)
    assert bye is not None and bye["suggestions"] == []


def test_small_talk_template_variety_across_sessions():
    replies = {small_talk_reply("xin chào", f"session-{i}", {})["message"] for i in range(15)}
    assert len(replies) >= 2


def test_pending_clarification_does_not_swallow_ack_complaint_or_laugh():
    pending_ctx = {"companies": ["FPT"], "_clarification_state": {"id": "metric"}}
    for word in ("ok", "được", "sai", "hahaha"):
        assert classify_small_talk(word) is not None
        assert small_talk_reply(word, "s1", pending_ctx, pending_clarification=True) is None


def test_courtesy_prefix_is_stripped_without_breaking_domain_terms():
    engine = _make_fake_engine()
    for q in ("chào bạn, giá fpt hôm nay", "ok giá FPT hôm nay"):
        res = asyncio.run(engine.answer(q, str(uuid4()), today=date(2026, 12, 4)))
        assert res["status"] == "EVIDENCE_READY"
        assert res["reason_code"] == "LATEST_STORED_PRICE"
        assert "FPT" in res["answering"]["draft"]
    assert strip_leading_courtesy("chào bán cổ phiếu FPT") is None


def test_non_small_talk_questions_stay_routed_normally():
    for sys_q in ("bạn là ai", "finmind là gì"):
        assert classify_small_talk(sys_q) is None
        assert classify_system_question(sys_q)["kind"] == "CAPABILITIES"
    for q in ("giá FPT", "ok FPT có bao nhiêu công ty con", "sai số liệu doanh thu FPT 2024"):
        assert classify_small_talk(q) is None


@pytest.mark.parametrize(
    "raw,expected_sub,forbidden_sub",
    [
        ("lãi ròng con FPT năm 2024", "loi nhuan sau thue", "con fpt"),
        ("có những mã bank nào", "ngan hang", None),
        ("hnay giá FPT", "hom nay", None),
        ("cty con của FPT", "cong ty con", None),
        ("công ty con FPT", "cong ty con", None),
        ("doanh số FPT 2024", "doanh thu", None),
        ("tin hot FPT", "tin tuc moi nhat", None),
    ],
)
def test_slang_and_abbreviation_normalization(raw, expected_sub, forbidden_sub):
    norm = normalize_user_text(raw)
    folded = _fold(norm)
    assert expected_sub in folded
    if forbidden_sub is not None:
        assert forbidden_sub not in folded
    if "FPT" in raw:
        assert "FPT" in norm


def test_bank_normalization_preserves_vietcombank():
    norm = normalize_user_text("Vietcombank làm gì?")
    assert "Vietcombank" in norm or "VCB" in norm


def test_compound_question_splitting_merging_and_guards():
    engine = _make_fake_engine()
    syms = set(TICKERS) | set(registered_symbols())

    # R1: price across multiple tickers
    r1 = asyncio.run(engine.answer("giá FPT và VCB hôm nay", str(uuid4()), today=date(2026, 12, 4)))
    assert r1["reason_code"] == "COMPOUND_ANSWER"
    assert "FPT" in r1["answering"]["draft"] and "VCB" in r1["answering"]["draft"]
    assert len(r1["compound_parts"]) == 2

    # R2: distinct intents in one message
    r2 = asyncio.run(
        engine.answer("giá FPT hôm nay và có bao nhiêu mã có thể xem", str(uuid4()), today=date(2026, 12, 4))
    )
    assert r2["reason_code"] == "COMPOUND_ANSWER"
    assert len(r2["compound_parts"]) == 2
    assert "FPT" in r2["answering"]["draft"] and "mã cổ phiếu" in r2["answering"]["draft"]

    # Guards: comparisons & multi-metric BCTC are NOT split
    assert split_compound("so sánh giá FPT và VCB", syms) == ["so sánh giá FPT và VCB"]
    assert split_compound("doanh thu và lợi nhuận FPT 2024", syms) == ["doanh thu và lợi nhuận FPT 2024"]

    # Citation renumbering unit test
    part1 = {
        "status": "EVIDENCE_READY",
        "reason_code": "OK",
        "scope": {"companies": ["FPT"]},
        "answering": {
            "status": "DRAFT_READY",
            "draft": "Doanh thu FPT [1].",
            "citations": [{"citation_number": 1, "title": "BCTC FPT"}],
            "manifest": {"components": {"gemini": True}},
        },
    }
    part2 = {
        "status": "EVIDENCE_READY",
        "reason_code": "OK",
        "scope": {"companies": ["VCB"]},
        "answering": {
            "status": "DRAFT_READY",
            "draft": "Giá VCB [1].",
            "citations": [{"citation_number": 1, "title": "Giá VCB"}],
            "manifest": {"components": {"gemini": False}},
        },
    }
    merged = merge_compound([("Doanh thu FPT?", part1), ("Giá VCB?", part2)], live_research.render_live_response, {})
    assert merged["reason_code"] == "COMPOUND_ANSWER"
    assert "Doanh thu FPT [1]." in merged["answering"]["draft"]
    assert "Giá VCB [2]." in merged["answering"]["draft"]
    assert [c["citation_number"] for c in merged["answering"]["citations"]] == [1, 2]
    assert merged["answering"]["manifest"]["components"]["gemini"] is True
    assert "evidence_packs" not in merged


def test_refusal_adds_company_suggestions():
    engine = _make_fake_engine()
    for q in ("giá mục tiêu FPT là bao nhiêu?", "chắc chắn nên mua FPT không"):
        res = asyncio.run(engine.answer(q, str(uuid4()), today=date(2026, 12, 4)))
        assert res["status"] == "UNSUPPORTED"
        assert isinstance(res.get("suggestions"), list) and len(res["suggestions"]) >= 1
        assert any("FPT" in s["label"] for s in res["suggestions"])
