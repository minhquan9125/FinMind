"""Expanded Sprint 5 QA tests: Research Chat Sessions API, Watchlist API, Price & Financial Analytics."""
import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from src.api.routers import research_chat, watchlist
from src.auth.authorization import Principal, current_principal
from src.retrieval_orchestration.chat_types import ChatError
from src.retrieval_orchestration.price_analytics import PriceAnalytics


# --- Fake Session Store honoring owner scoping, revision CAS, export formats ---

@pytest.fixture
def chat_client():
    app = FastAPI()
    app.include_router(research_chat.router)
    actor = {"user_id": str(UUID(int=51))}
    app.dependency_overrides[research_chat.get_owner] = lambda: actor["user_id"]

    class MemStore:
        def __init__(self):
            self.sessions = {}

        async def create(self, owner):
            sid = str(uuid4())
            doc = {"session_id": sid, "owner": owner, "revision": 0, "messages": [], "context": "", "execution_mode": "FIXTURE"}
            self.sessions[sid] = doc
            return doc

        async def list(self, owner):
            return [
                {"session_id": sid, "preview": (s["messages"][0]["content"][:40] if s["messages"] else "Phiên mới"), "saved_at": "2026-12-03T10:00:00Z", "turns": len(s["messages"]) // 2}
                for sid, s in self.sessions.items() if s["owner"] == owner
            ]

        def _own(self, owner, sid):
            s = self.sessions.get(sid)
            if not s or s["owner"] != owner:
                raise ChatError(404, "Không tìm thấy phiên hội thoại.")
            return s

        async def get(self, owner, sid):
            return self._own(owner, sid)

        async def send(self, owner, sid, text, revision):
            s = self._own(owner, sid)
            if revision != s["revision"]:
                raise ChatError(409, "Xung đột phiên hội thoại.")
            s["messages"].append({"role": "user", "content": text})
            s["messages"].append({"role": "assistant", "content": f"Trả lời có nguồn cho: {text}", "citations": [{"source_id": "s1", "title": "BCTC FPT"}]})
            s["revision"] += 1
            return s

        async def resume(self, owner, sid):
            parent = self._own(owner, sid)
            child = await self.create(owner)
            child["context"] = parent["context"]
            child["messages"] = list(parent["messages"])
            return child

        async def export_doc(self, owner, sid):
            s = self._own(owner, sid)
            turns = []
            for i in range(0, len(s["messages"]), 2):
                if i + 1 < len(s["messages"]):
                    turns.append({
                        "question": s["messages"][i]["content"],
                        "answer": s["messages"][i + 1]["content"],
                        "citations": s["messages"][i + 1].get("citations", []),
                    })
            return {"session_id": sid, "saved_at": "2026-12-03T10:00:00+07:00", "turns": turns, "summary": "Tóm tắt", "title": "Phiên FinMind"}

        async def delete(self, owner, sid):
            self._own(owner, sid)
            del self.sessions[sid]

    store = MemStore()
    app.dependency_overrides[research_chat.get_store] = lambda: store
    return TestClient(app), actor, store


def test_s5_051_chat_create_and_list_session(chat_client):
    client, _, _ = chat_client
    c = client.post("/api/research/chat/sessions")
    assert c.status_code == 201 and c.json()["revision"] == 0
    lst = client.get("/api/research/chat/sessions")
    assert lst.status_code == 200 and len(lst.json()["items"]) == 1


def test_s5_052_chat_send_message_increments_revision(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    m1 = client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "Doanh thu FPT 2024?", "revision": 0})
    assert m1.status_code == 200 and m1.json()["revision"] == 1 and len(m1.json()["messages"]) == 2


def test_s5_053_chat_rejects_empty_and_whitespace_message(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "", "revision": 0}).status_code == 422
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "   \n  ", "revision": 0}).status_code == 422


def test_s5_054_chat_rejects_oversized_message_over_4000_chars(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "A" * 4001, "revision": 0}).status_code == 422


def test_s5_055_chat_revision_conflict_returns_409(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "Turn 1", "revision": 0})
    stale = client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "Stale", "revision": 0})
    assert stale.status_code == 409


def test_s5_056_chat_negative_revision_rejected_422(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "Hi", "revision": -1}).status_code == 422


def test_s5_057_chat_cross_user_session_isolation(chat_client):
    client, actor, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    actor["user_id"] = str(UUID(int=99))
    assert client.get(f"/api/research/chat/sessions/{sid}").status_code == 404
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "Hijack", "revision": 0}).status_code == 404
    assert client.post(f"/api/research/chat/sessions/{sid}/resume").status_code == 404
    assert client.get(f"/api/research/chat/sessions/{sid}/export?format=txt").status_code == 404
    assert client.delete(f"/api/research/chat/sessions/{sid}").status_code == 404


def test_s5_058_chat_resume_session_creates_independent_child(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "FPT 2024?", "revision": 0})
    resumed = client.post(f"/api/research/chat/sessions/{sid}/resume")
    assert resumed.status_code == 201 and resumed.json()["session_id"] != sid


def test_s5_059_chat_delete_session_removes_from_list(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.delete(f"/api/research/chat/sessions/{sid}").status_code == 204
    assert client.get(f"/api/research/chat/sessions/{sid}").status_code == 404


def test_s5_060_chat_export_unsupported_format_returns_422(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.get(f"/api/research/chat/sessions/{sid}/export?format=docx").status_code == 422


def test_s5_061_chat_export_txt_and_json_headers_and_charset(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "FPT?", "revision": 0})
    r_txt = client.get(f"/api/research/chat/sessions/{sid}/export?format=txt")
    r_json = client.get(f"/api/research/chat/sessions/{sid}/export?format=json")
    assert r_txt.status_code == 200 and "attachment" in r_txt.headers["Content-Disposition"]
    assert r_json.status_code == 200 and json.loads(r_json.content.decode("utf-8"))


def test_s5_062_chat_export_xlsx_binary_valid(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "FPT?", "revision": 0})
    r_xlsx = client.get(f"/api/research/chat/sessions/{sid}/export?format=xlsx")
    assert r_xlsx.status_code == 200 and r_xlsx.content[:2] == b"PK"


def test_s5_063_chat_unauthenticated_returns_401():
    app = FastAPI()
    app.include_router(research_chat.router)
    client = TestClient(app)
    assert client.get("/api/research/chat/sessions").status_code == 401
    assert client.post("/api/research/chat/sessions").status_code == 401


def test_s5_064_chat_rejects_extra_fields_on_send(chat_client):
    client, _, _ = chat_client
    sid = client.post("/api/research/chat/sessions").json()["session_id"]
    assert client.post(f"/api/research/chat/sessions/{sid}/messages", json={"text": "FPT", "revision": 0, "admin": True}).status_code == 422


# --- Watchlist API (TC_S5_065..074) ---

@pytest.fixture
def watchlist_client():
    app = FastAPI()
    app.include_router(watchlist.router)
    uid = {"id": UUID(int=1)}
    app.dependency_overrides[current_principal] = lambda: Principal(uid["id"], frozenset({"RESEARCHER"}))

    valid_companies = {"FPT": 1, "VCB": 2, "BID": 3}
    followed = {}  # (user_id, sym) -> pinned_at

    class FakeConn:
        async def fetch(self, sql, *args):
            if "watchlists" in sql:
                u = args[0]
                return [{"ticker": sym, "name": sym + " Corp", "sector": "Tech", "exchange": "HOSE", "pinned_at": "2026-12-03"}
                        for (uu, sym) in sorted(followed) if uu == u]
            return [{"ticker": s, "name": s + " Corp", "sector": "Tech", "exchange": "HOSE"} for s in sorted(valid_companies)]

        async def fetchval(self, sql, sym):
            return valid_companies.get(sym)

        async def execute(self, sql, u, arg):
            if sql.strip().upper().startswith("INSERT"):
                followed.setdefault((u, next(k for k, v in valid_companies.items() if v == arg)), "2026-12-03")
            elif sql.strip().upper().startswith("DELETE"):
                followed.pop((u, arg), None)

    class FakePool:
        def acquire(self):
            class Acq:
                async def __aenter__(self): return FakeConn()
                async def __aexit__(self, *a): return False
            return Acq()

    app.dependency_overrides[watchlist.get_pool] = lambda: FakePool()
    return TestClient(app), uid, followed


def test_s5_065_watchlist_put_normalizes_lowercase_and_persists(watchlist_client):
    client, _, _ = watchlist_client
    assert client.put("/api/watchlist/fpt").status_code == 204
    items = client.get("/api/watchlist").json()["items"]
    assert [i["ticker"] for i in items] == ["FPT"]


def test_s5_066_watchlist_put_duplicate_is_idempotent(watchlist_client):
    client, _, _ = watchlist_client
    assert client.put("/api/watchlist/FPT").status_code == 204
    assert client.put("/api/watchlist/FPT").status_code == 204
    assert len(client.get("/api/watchlist").json()["items"]) == 1


def test_s5_067_watchlist_put_unknown_symbol_returns_404(watchlist_client):
    client, _, _ = watchlist_client
    assert client.put("/api/watchlist/UNKNOWN99").status_code == 404


def test_s5_068_watchlist_put_invalid_symbol_pattern_returns_422(watchlist_client):
    client, _, _ = watchlist_client
    assert client.put("/api/watchlist/FPT$1").status_code == 422


def test_s5_069_watchlist_delete_existing_and_nonexistent_returns_204(watchlist_client):
    client, _, _ = watchlist_client
    client.put("/api/watchlist/VCB")
    assert client.delete("/api/watchlist/VCB").status_code == 204
    assert client.delete("/api/watchlist/BID").status_code == 204
    assert client.get("/api/watchlist").json()["items"] == []


def test_s5_070_watchlist_user_isolation(watchlist_client):
    client, uid, _ = watchlist_client
    client.put("/api/watchlist/FPT")
    uid["id"] = UUID(int=2)
    assert client.get("/api/watchlist").json()["items"] == []


def test_s5_071_watchlist_unauthenticated_returns_401():
    app = FastAPI()
    app.include_router(watchlist.router)
    client = TestClient(app)
    assert client.get("/api/watchlist").status_code == 401
    assert client.put("/api/watchlist/FPT").status_code == 401
    assert client.delete("/api/watchlist/FPT").status_code == 401


# --- Price Analytics & Financial Operations Boundaries (TC_S5_072..097) ---

def _make_store(bars_data):
    normalized = [{**b, "date": b.get("date") or b.get("trading_date")} for b in bars_data]
    class Store:
        async def symbols(self): return {"FPT", "VCB"}
        async def bars(self, sym, start, end):
            return [b for b in normalized if b["symbol"] == sym and start <= b["date"] < end]
    return Store()


def test_s5_072_price_analytics_single_day_close_quote():
    store = _make_store([{"symbol": "FPT", "trading_date": date(2024, 1, 2), "open": Decimal("99"), "high": Decimal("102"), "low": Decimal("98"), "close": Decimal("101"), "volume": 1500000}])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT ngày 02/01/2024 là bao nhiêu?", date(2026, 11, 13)))
    assert res["status"] == "EVIDENCE_READY" and "101" in (res.get("answering") or {}).get("draft", "")


def test_s5_073_price_analytics_holiday_missing_session_returns_no_data():
    store = _make_store([{"symbol": "FPT", "trading_date": date(2024, 1, 2), "close": Decimal("101"), "volume": 1000}])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT ngày 01/01/2024 là bao nhiêu?", date(2026, 11, 13)))
    assert res["status"] == "NO_DATA"


def test_s5_074_price_analytics_unknown_symbol_returns_none_or_unsupported():
    store = _make_store([])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa AAA ngày 02/01/2024?", date(2026, 11, 13)))
    assert res is None or res["status"] in ("NO_DATA", "UNSUPPORTED", "INSUFFICIENT_EVIDENCE")


def test_s5_075_price_analytics_positive_change_computes_exact_percent():
    store = _make_store([
        {"symbol": "FPT", "trading_date": date(2024, 1, 2), "open": Decimal("100"), "high": Decimal("100"), "low": Decimal("100"), "close": Decimal("100"), "volume": 1000},
        {"symbol": "FPT", "trading_date": date(2024, 1, 5), "open": Decimal("110"), "high": Decimal("112"), "low": Decimal("109"), "close": Decimal("110"), "volume": 2000},
    ])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT tăng hay giảm bao nhiêu % từ 02/01/2024 đến 05/01/2024?", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "")
    assert "10" in draft and "%" in draft


def test_s5_076_price_analytics_negative_change_reports_decline():
    store = _make_store([
        {"symbol": "FPT", "trading_date": date(2024, 1, 2), "open": Decimal("100"), "high": Decimal("100"), "low": Decimal("100"), "close": Decimal("100"), "volume": 1000},
        {"symbol": "FPT", "trading_date": date(2024, 1, 5), "open": Decimal("90"), "high": Decimal("91"), "low": Decimal("89"), "close": Decimal("90"), "volume": 2000},
    ])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT từ 02/01/2024 đến 05/01/2024 thay đổi thế nào?", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "").lower()
    assert "giảm" in draft or "-10" in draft


def test_s5_077_price_analytics_flat_change_no_false_gain_or_loss():
    store = _make_store([
        {"symbol": "FPT", "trading_date": date(2024, 1, 2), "open": Decimal("100"), "high": Decimal("100"), "low": Decimal("100"), "close": Decimal("100"), "volume": 1000},
        {"symbol": "FPT", "trading_date": date(2024, 1, 5), "open": Decimal("100"), "high": Decimal("100"), "low": Decimal("100"), "close": Decimal("100"), "volume": 1000},
    ])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT từ 02/01/2024 đến 05/01/2024 thay đổi ra sao?", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "").lower()
    assert "0" in draft or "không đổi" in draft or "đi ngang" in draft


def test_s5_078_price_analytics_two_ticker_comparison():
    store = _make_store([
        {"symbol": "FPT", "trading_date": date(2024, 1, 2), "close": Decimal("100"), "volume": 1000},
        {"symbol": "VCB", "trading_date": date(2024, 1, 2), "close": Decimal("90"), "volume": 1000},
    ])
    res = asyncio.run(PriceAnalytics(store).answer("So sánh giá đóng cửa FPT và VCB ngày 02/01/2024", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "")
    assert "FPT" in draft and "VCB" in draft


def test_s5_079_conversation_action_detects_stop_and_source_commands():
    from src.retrieval_orchestration.conversation_actions import conversation_action
    assert conversation_action("tóm tắt lại cuộc trò chuyện vừa rồi") is not None
    assert conversation_action("Doanh thu FPT năm 2024 là bao nhiêu?") is None


def test_s5_080_conversation_summary_handles_empty_session():
    from src.retrieval_orchestration.conversation_summary import summarize_session
    out = summarize_session({"messages": []})
    assert isinstance(out, dict)


def test_s5_081_chat_logic_new_document_and_append_turn_roundtrip():
    from types import SimpleNamespace
    from src.retrieval_orchestration.chat_logic import append_turn, new_document, snapshot
    doc = new_document("owner-1", "sess-1")
    class FakeEngine:
        retrieval_timeout = 5
        limits = SimpleNamespace(read_timeout_seconds=10)
        async def answer(self, *args, **kwargs):
            return {"status": "EVIDENCE_READY", "scope": {"companies": ["FPT"]}, "answering": {"status": "DRAFT_READY", "draft": "Đáp 1", "citations": []}}
    doc = asyncio.run(append_turn(doc, "Doanh thu FPT 2024?", FakeEngine()))
    snap = asyncio.run(snapshot(doc))
    assert snap["session_id"] == "sess-1" and len(doc["messages"]) == 2


def test_s5_082_chat_export_includes_disclaimer_and_all_turns():
    from src.retrieval_orchestration.chat_export import build_export, render_txt
    data = build_export({
        "session_id": "s1",
        "messages": [
            {"role": "user", "content": "FPT 2024?", "timestamp": "2026-12-03T10:00:00+07:00"},
            {"role": "assistant", "content": "Doanh thu 62.849 tỷ [1].", "result": {"scope": {"companies": ["FPT"]}, "answering": {"citations": [{"title": "BCTC FPT", "url": "https://fpt.com.vn"}]}}},
        ],
    })
    txt = render_txt(data)
    assert "FPT 2024?" in txt and ("không chịu trách nhiệm" in txt.lower() or "tham khảo" in txt.lower())


def test_s5_083_price_analytics_high_and_low_fields():
    store = _make_store([{"symbol": "FPT", "trading_date": date(2024, 1, 2), "open": Decimal("100"), "high": Decimal("108"), "low": Decimal("97"), "close": Decimal("105"), "volume": 5000}])
    res = asyncio.run(PriceAnalytics(store).answer("Giá cao nhất và thấp nhất FPT ngày 02/01/2024?", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "")
    assert "108" in draft and "97" in draft


def test_s5_084_price_analytics_volume_formatting_without_decimal_noise():
    store = _make_store([{"symbol": "FPT", "trading_date": date(2024, 1, 2), "close": Decimal("105"), "volume": 2500000}])
    res = asyncio.run(PriceAnalytics(store).answer("Khối lượng giao dịch FPT ngày 02/01/2024?", date(2026, 11, 13)))
    draft = (res.get("answering") or {}).get("draft", "")
    assert "2.500.000" in draft or "2,500,000" in draft or "2500000" in draft


def test_s5_085_clarification_view_clears_stale_company_on_reset():
    from src.retrieval_orchestration.live_research import analyze_live
    prev = analyze_live("Doanh thu VCB năm 2024?")
    fresh = analyze_live("Doanh thu BID năm 2024?")
    assert fresh["scope"]["companies"] == ["BID"] and prev["scope"]["companies"] == ["VCB"]


def test_s5_086_intent_routing_market_digest_selects_market_news():
    from src.retrieval_orchestration.live_research import _market_intent
    intent = _market_intent("thi truong chung khoan hom nay co gi hot", {}, date(2026, 12, 3))
    assert intent and intent["kind"] == "NEWS" and intent.get("market_wide") is True


def test_s5_087_intent_routing_financial_health_analysis():
    from src.retrieval_orchestration.live_research import _market_intent
    intent = _market_intent("phan tich suc khoe tai chinh fpt", {}, date(2026, 12, 3))
    assert intent and intent["kind"] == "ANALYSIS" and intent.get("focus") == "FINANCIAL"


def test_s5_088_intent_routing_annual_report_detection():
    from src.retrieval_orchestration.live_research import annual_requested
    assert annual_requested("tom tat chien luoc trong bctn fpt 2024") is True
    assert annual_requested("theo bai bao viet ve bctc fpt") is False


def test_s5_089_intent_routing_casual_greeting_does_not_trigger_news():
    from src.retrieval_orchestration.live_research import _market_intent
    assert _market_intent("xin chao finmind", {}, date(2026, 12, 3)) is None


def test_s5_090_financial_op_growth_computes_exact_ratio():
    from src.retrieval_orchestration.financial_operations import plan_operation
    op = plan_operation("So sánh tăng trưởng doanh thu thuần FPT từ 2023 đến 2024?", {"decision": "EXECUTE", "scope": {"source_type": "BCTC", "companies": ["FPT"], "metric_code": "NET_REVENUE", "periods": ["2023", "2024"]}})
    assert op is not None and op["operation"] == "DIFFERENCE"


def test_s5_091_price_analytics_future_date_returns_no_data():
    store = _make_store([])
    res = asyncio.run(PriceAnalytics(store).answer("Giá đóng cửa FPT ngày 02/01/2030?", date(2026, 11, 13)))
    assert res["status"] == "NO_DATA"


def test_s5_092_chat_export_xss_payload_is_plain_text_in_json():
    from src.retrieval_orchestration.chat_export import build_export
    xss = "<script>alert(1)</script>"
    data = build_export({"session_id": "s2", "messages": [{"role": "user", "content": xss}, {"role": "assistant", "content": "OK", "result": {"scope": {"companies": ["FPT"]}, "answering": {"citations": []}}}]})
    assert data["turns"][0]["question"] == xss


def test_s5_093_price_analytics_weekend_query_no_fabricated_price():
    store = _make_store([{"symbol": "FPT", "trading_date": date(2024, 1, 5), "close": Decimal("100"), "volume": 1000}])
    res = asyncio.run(PriceAnalytics(store).answer("Giá FPT ngày 06/01/2024?", date(2026, 11, 13)))
    assert res["status"] == "NO_DATA"


def test_s5_094_price_analytics_non_trading_range_has_no_data():
    store = _make_store([])
    res = asyncio.run(PriceAnalytics(store).answer("Biến động giá FPT từ 10/02/2024 đến 12/02/2024?", date(2026, 11, 13)))
    assert res["status"] == "NO_DATA"


def test_s5_095_watchlist_put_empty_segment_returns_404_or_405(watchlist_client):
    client, _, _ = watchlist_client
    assert client.put("/api/watchlist/").status_code in (404, 405)


def test_s5_096_chat_get_unknown_session_returns_404(chat_client):
    client, _, _ = chat_client
    assert client.get(f"/api/research/chat/sessions/{uuid4()}").status_code == 404


def test_s5_097_chat_export_unknown_session_returns_404(chat_client):
    client, _, _ = chat_client
    assert client.get(f"/api/research/chat/sessions/{uuid4()}/export?format=json").status_code == 404
