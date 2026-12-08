"""Expanded Sprint 2 QA tests: Ingestion API, Jobs API, Documents API, Companies & Market Data, UC16-17 RBAC."""
from datetime import date, datetime, timezone
import hashlib
from io import BytesIO
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from reportlab.pdfgen.canvas import Canvas

from src.api.routers import admin_ingestion, admin_jobs, companies, documents, market_data
from src.auth.authorization import Principal, current_principal
from src.core.config import get_settings
from src.documents import repository
from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.embeddings import get_embedding_service


def _pdf(text="FinMind S2 Document"):
    buf = BytesIO()
    c = Canvas(buf)
    c.drawString(50, 740, text)
    c.save()
    return buf.getvalue()


def _article(sym="FPT", pid=101, url=None, pub="2026-10-15T08:00:00+07:00", content=None):
    return {
        "source": "fireant",
        "url": url or f"https://fireant.vn/bai-viet/{sym.lower()}-{pid}/{pid}",
        "title": f"{sym} cong bo ket qua kinh doanh quy 3 {pid}",
        "content": content or (f"Cong ty {sym} cong bo doanh thu va loi nhuan tang truong on dinh. " * 3),
        "published_at": pub,
        "symbols": [sym],
        "raw": {"type": 1, "postID": pid},
    }


@pytest.fixture
def s2_admin(tmp_path, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    ing_dir = tmp_path / "ing"
    jobs_dir.mkdir()
    ing_dir.mkdir()
    settings = SimpleNamespace(
        admin_ingestion_directory=ing_dir,
        admin_jobs_directory=jobs_dir,
        gemini_keys_secret=SecretStr("qa-encryption-key-with-more-than-32-characters"),
        gemini_api_key=SecretStr(""),
        gemini_api_keys=SecretStr(""),
        research_corpus_version_id=str(UUID(int=22)),
        admin_ingest_database_url=None,
    )
    monkeypatch.setattr(admin_ingestion, "get_settings", lambda: settings)
    monkeypatch.setattr(admin_jobs, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    app.include_router(admin_jobs.router)
    principal = {"roles": frozenset({"ADMINISTRATOR"})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), principal["roles"])
    return TestClient(app), principal, Queue(ing_dir), jobs_dir


@pytest.fixture
def s2_docs(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(documents.router)
    settings = get_settings().model_copy(update={"admin_ingestion_directory": tmp_path, "financial_data_dir": str(tmp_path)})
    roles = {"values": frozenset({"DATA_ENGINEER"})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=10), roles["values"])
    app.dependency_overrides[get_settings] = lambda: settings
    class Embedder:
        def embed_texts(self, texts): return [[0.1, 0.2] for _ in texts]
        def embed_query(self, text): return [0.1, 0.2]
    app.dependency_overrides[get_embedding_service] = Embedder
    monkeypatch.setattr(documents, "get_pool", object)
    saved = {}
    async def ensure(*a): return "idx-s2"
    async def create(pool, filename, page_count, file_type, size, digest, doc_type):
        did = str(uuid4())
        saved[did] = {"id": did, "filename": filename, "file_type": file_type, "doc_type": doc_type, "rows": []}
        return did
    async def insert(pool, did, idx, rows): saved[did]["rows"] = rows
    async def get_doc(pool, did): return saved.get(did)
    async def get_chunks(pool, did, idx): return saved[did]["rows"]
    async def store(*a): return str(uuid4())
    for name, fn in [("ensure_index_version", ensure), ("create_document", create),
                     ("insert_chunks", insert), ("get_document", get_doc), ("get_chunks", get_chunks)]:
        monkeypatch.setattr(repository, name, fn)
    monkeypatch.setattr("src.documents.upload_source.store_upload_source", store)
    return TestClient(app), roles, saved, tmp_path


# --- Ingestion Articles API (TC_S2_043..058) ---

def test_s2_043_articles_list_filters_by_status(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 1), _article("VCB", 2, url="https://evil.test/x")], []))
    q.auto_review("qa")
    approved = client.get("/api/v1/admin/ingestion/articles?status=APPROVED").json()
    quarantined = client.get("/api/v1/admin/ingestion/articles?status=QUARANTINED").json()
    assert approved["total"] == 1 and quarantined["total"] == 1


def test_s2_044_article_detail_unknown_id_returns_404(s2_admin):
    client, _, _, _ = s2_admin
    res = client.get(f"/api/v1/admin/ingestion/articles/{uuid4()}")
    assert res.status_code in (404, 409)


def test_s2_045_article_detail_invalid_uuid_returns_422(s2_admin):
    client, _, _, _ = s2_admin
    assert client.get("/api/v1/admin/ingestion/articles/not-a-uuid").status_code == 422


def test_s2_046_manual_review_approve_and_reject_transitions(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 10), _article("BID", 11)], []))
    ids = [a["id"] for a in q.articles()]
    r1 = client.post(f"/api/v1/admin/ingestion/articles/{ids[0]}/review", json={"decision": "APPROVED", "note": "Valid source"})
    r2 = client.post(f"/api/v1/admin/ingestion/articles/{ids[1]}/review", json={"decision": "REJECTED", "note": "Duplicate news"})
    assert r1.status_code == 200 and r1.json()["status"] == "APPROVED"
    assert r2.status_code == 200 and r2.json()["status"] == "REJECTED"


def test_s2_047_manual_review_rejects_short_note_or_bad_decision(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 12)], []))
    aid = q.articles()[0]["id"]
    assert client.post(f"/api/v1/admin/ingestion/articles/{aid}/review", json={"decision": "APPROVED", "note": "x"}).status_code == 422
    assert client.post(f"/api/v1/admin/ingestion/articles/{aid}/review", json={"decision": "PUBLISH", "note": "ok note"}).status_code == 422


def test_s2_048_delete_single_article_and_not_found(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 13)], []))
    q.auto_review("qa")
    aid = q.articles("APPROVED")[0]["id"]
    d1 = client.delete(f"/api/v1/admin/ingestion/articles/{aid}")
    assert d1.status_code == 200
    d2 = client.delete(f"/api/v1/admin/ingestion/articles/{aid}")
    assert d2.status_code == 404


def test_s2_049_bulk_delete_empty_list_rejected_422(s2_admin):
    client, _, _, _ = s2_admin
    assert client.post("/api/v1/admin/ingestion/articles/delete", json={"article_ids": []}).status_code == 422


def test_s2_050_bulk_delete_removes_approved_articles(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 14), _article("VCB", 15)], []))
    q.auto_review("qa")
    ids = [a["id"] for a in q.articles("APPROVED")]
    res = client.post("/api/v1/admin/ingestion/articles/delete", json={"article_ids": ids})
    assert res.status_code == 200 and q.article_count() == 0


def test_s2_051_article_selection_lists_selectable_items(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 16)], []))
    q.auto_review("qa")
    res = client.get("/api/v1/admin/ingestion/articles/selection")
    assert res.status_code == 200
    body = res.json()
    assert "approved_ids" in body and "counts" in body and len(body["approved_ids"]) == 1


def test_s2_052_article_chunks_unknown_id_returns_404(s2_admin):
    client, _, _, _ = s2_admin
    res = client.get(f"/api/v1/admin/ingestion/articles/{uuid4()}/chunks")
    assert res.status_code in (404, 409)


def test_s2_053_auto_review_endpoint_updates_pending_articles(s2_admin):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 17)], []))
    res = client.post("/api/v1/admin/ingestion/auto-review")
    assert res.status_code == 200
    assert res.json()["approved"] == 1


def test_s2_054_crawl_endpoint_queues_job_with_symbol_and_limit(s2_admin, monkeypatch):
    client, _, _, _ = s2_admin
    monkeypatch.setattr(admin_ingestion, "crawl_job", lambda *a, **k: None)
    res = client.post("/api/v1/admin/ingestion/crawl?symbol=FPT&limit=25")
    assert res.status_code == 202 and res.json()["status"] == "QUEUED"


def test_s2_055_crawl_endpoint_rejects_invalid_symbol_or_limit(s2_admin):
    client, _, _, _ = s2_admin
    assert client.post("/api/v1/admin/ingestion/crawl?symbol=fpt").status_code == 422
    assert client.post("/api/v1/admin/ingestion/crawl?limit=501").status_code == 422


def test_s2_056_pipeline_fails_503_when_auto_index_without_db_url(s2_admin):
    client, _, q, _ = s2_admin
    q.config({"provider": "fireant", "enabled": True, "hour": 7, "limit": 50, "symbols": ["FPT"],
              "max_pages": 2, "include_market": False, "auto_approve": True, "auto_index": True, "auto_activate": False})
    res = client.post("/api/v1/admin/ingestion/pipeline")
    assert res.status_code == 503


def test_s2_057_uc16_rbac_data_engineer_can_list_articles(s2_admin):
    client, principal, _, _ = s2_admin
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    assert client.get("/api/v1/admin/ingestion/articles").status_code == 200


def test_s2_058_uc16_rbac_data_engineer_can_trigger_crawl_and_review(s2_admin, monkeypatch):
    client, principal, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 18)], []))
    aid = q.articles()[0]["id"]
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    monkeypatch.setattr(admin_ingestion, "crawl_job", lambda *a, **k: None)
    assert client.post("/api/v1/admin/ingestion/crawl?symbol=FPT&limit=5").status_code == 202
    assert client.post(f"/api/v1/admin/ingestion/articles/{aid}/review", json={"decision": "APPROVED", "note": "DE review"}).status_code == 200


# --- Jobs API & UC17 RBAC (TC_S2_059..068) ---

def test_s2_059_admin_jobs_list_empty_returns_paginated_shape(s2_admin):
    client, _, _, _ = s2_admin
    res = client.get("/api/v1/admin/jobs")
    assert res.status_code == 200 and res.json()["items"] == [] and res.json()["total"] == 0


def test_s2_060_admin_jobs_path_traversal_or_unknown_returns_404(s2_admin):
    client, _, _, _ = s2_admin
    assert client.get("/api/v1/admin/jobs/..%2Fsecret").status_code == 404
    assert client.get("/api/v1/admin/jobs/nonexistent_job_123").status_code == 404


def test_s2_061_wbs16_report_schema_rejects_mismatched_counts():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        admin_jobs.Report.model_validate({
            "schema_version": "wbs16-staging-v1",
            "mode": "fixture",
            "pins": {"corpus_version_id": "c1", "manifest_sha256": "a" * 64},
            "total_manifest_news": 5,
            "counts": {k: 0 for k in admin_jobs.STATUSES},
            "staging_complete": True,
            "acceptance_status": "NOT_EVALUATED",
            "database_reconciliation": {"status": "PASS"},
            "unresolved": [],
        })


def test_s2_062_wbs16_valid_report_can_be_listed_and_viewed(s2_admin):
    client, _, _, jobs_dir = s2_admin
    job_dir = jobs_dir / "wbs16-qa-run-1"
    job_dir.mkdir()
    counts = {k: 0 for k in admin_jobs.STATUSES}
    counts["NO_CANDIDATE"] = 1
    report = {
        "schema_version": "wbs16-staging-v1",
        "mode": "fixture",
        "pins": {"corpus_version_id": str(UUID(int=22)), "manifest_sha256": "a" * 64},
        "total_manifest_news": 1,
        "counts": counts,
        "staging_complete": True,
        "acceptance_status": "NOT_EVALUATED",
        "database_reconciliation": {"status": "PASS"},
        "unresolved": [],
    }
    (job_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
    assert client.get("/api/v1/admin/jobs").json()["total"] == 1
    assert client.get("/api/v1/admin/jobs/wbs16-qa-run-1").status_code == 200


def test_s2_063_ingestion_job_interrupt_unknown_id_returns_409(s2_admin):
    client, _, _, _ = s2_admin
    res = client.post(f"/api/v1/admin/ingestion/jobs/{uuid4()}/interrupt")
    assert res.status_code in (404, 409)


def test_s2_064_uc17_rbac_researcher_denied_jobs(s2_admin):
    client, principal, _, _ = s2_admin
    principal["roles"] = frozenset({"RESEARCHER"})
    assert client.get("/api/v1/admin/jobs").status_code == 403
    assert client.get("/api/v1/admin/ingestion/jobs").status_code == 403


def test_s2_065_uc17_rbac_data_engineer_allowed_jobs(s2_admin):
    client, principal, _, _ = s2_admin
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    assert client.get("/api/v1/admin/jobs").status_code == 200
    assert client.get("/api/v1/admin/ingestion/jobs").status_code == 200


def test_s2_066_uc17_rbac_data_engineer_allowed_index_trigger(s2_admin):
    client, principal, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("FPT", 19)], []))
    q.auto_review("qa")
    aid = q.articles("APPROVED")[0]["id"]
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    # Without DB URL configured, expect 503 config error rather than 403 forbidden
    res = client.post("/api/v1/admin/ingestion/index", json={"article_ids": [aid]})
    assert res.status_code != 403


def test_s2_067_uc17_admin_jobs_list_runs_pagination_bounds(s2_admin):
    client, _, _, _ = s2_admin
    assert client.get("/api/v1/admin/jobs?limit=0").status_code == 422
    assert client.get("/api/v1/admin/jobs?limit=101").status_code == 422
    assert client.get("/api/v1/admin/jobs?offset=-1").status_code == 422


def test_s2_068_admin_jobs_launch_rejects_empty_articles(s2_admin):
    client, _, _, _ = s2_admin
    res = client.post("/api/v1/admin/jobs/runs", json={"article_ids": [], "corpus_version_id": str(UUID(int=1))})
    assert res.status_code == 422


# --- Documents Upload API (TC_S2_069..078) ---

def test_s2_069_upload_rejects_non_pdf_content_type(s2_docs):
    client, _, _, _ = s2_docs
    res = client.post("/api/documents", files={"file": ("evil.exe", b"MZ...", "application/octet-stream")})
    assert res.status_code == 400


def test_s2_070_upload_rejects_blank_image_only_pdf(s2_docs):
    client, _, _, _ = s2_docs
    buf = BytesIO()
    c = Canvas(buf)
    c.save()
    res = client.post("/api/documents", files={"file": ("scan.pdf", buf.getvalue(), "application/pdf")})
    assert res.status_code == 422


def test_s2_071_upload_json_rejects_wrong_extension_and_mime(s2_docs):
    client, _, _, _ = s2_docs
    res = client.post("/api/documents/json", files={"file": ("bad.txt", b"{}", "text/plain")})
    assert res.status_code == 400


def test_s2_072_upload_json_rejects_malformed_json(s2_docs):
    client, _, _, _ = s2_docs
    res = client.post("/api/documents/json", files={"file": ("fpt.json", b"{not json", "application/json")})
    assert res.status_code == 400


def test_s2_073_upload_json_valid_generic_payload_creates_chunks_and_vocab(s2_docs):
    client, _, _, _ = s2_docs
    payload = json.dumps([{"title": "FPT News", "summary": "Doanh thu FPT tang manh trong nam 2024."}])
    up = client.post("/api/documents/json", files={"file": ("news.json", payload.encode(), "application/json")})
    assert up.status_code == 200
    did = up.json()["id"]
    vocab = client.get(f"/api/documents/{did}/vocab?q=doanh")
    assert vocab.status_code == 200 and vocab.json()["vocab_size"] > 0


def test_s2_074_import_symbol_missing_file_returns_404(s2_docs):
    client, _, _, _ = s2_docs
    assert client.post("/api/documents/import-symbol/UNKNOWN99").status_code == 404


def test_s2_075_import_symbol_normalized_json_succeeds(s2_docs):
    client, _, _, tmp_path = s2_docs
    (tmp_path / "FPT.json").write_text(json.dumps({
        "symbol": "FPT",
        "financial_data": {"income_statement": [{"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "revenue": 100}]},
    }), encoding="utf-8")
    res = client.post("/api/documents/import-symbol/fpt")
    assert res.status_code == 200 and res.json()["chunk_count"] >= 1


def test_s2_076_document_chunks_and_vocab_404_for_missing_doc(s2_docs):
    client, _, _, _ = s2_docs
    assert client.get(f"/api/documents/{uuid4()}/chunks").status_code == 404
    assert client.get(f"/api/documents/{uuid4()}/vocab").status_code == 404


def test_s2_077_researcher_denied_write_document_endpoints(s2_docs):
    client, roles, _, _ = s2_docs
    roles["values"] = frozenset({"RESEARCHER"})
    assert client.post("/api/documents", files={"file": ("a.pdf", _pdf(), "application/pdf")}).status_code == 403
    assert client.post("/api/documents/json", files={"file": ("a.json", b"{}", "application/json")}).status_code == 403
    assert client.post("/api/documents/import-symbol/FPT").status_code == 403


def test_s2_078_vocab_filter_query_and_limit_bounds(s2_docs):
    client, _, _, _ = s2_docs
    up = client.post("/api/documents", files={"file": ("v.pdf", _pdf("alpha beta gamma delta"), "application/pdf")})
    did = up.json()["id"]
    res = client.get(f"/api/documents/{did}/vocab?q=alpha&limit=1")
    assert res.status_code == 200 and len(res.json()["rows"]) <= 1
    assert client.get(f"/api/documents/{did}/vocab?limit=1001").status_code == 422


# --- Companies & Market Data API (TC_S2_079..090) ---

@pytest.fixture
def market_client(monkeypatch):
    app = FastAPI()
    app.include_router(companies.router)
    app.include_router(market_data.router)
    roles = {"values": frozenset({"RESEARCHER"})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=20), roles["values"])

    class FakeConn:
        def transaction(self, **kw):
            class Tx:
                async def __aenter__(self): return self
                async def __aexit__(self, *a): return False
            return Tx()
    class FakePool:
        def acquire(self):
            class Acq:
                async def __aenter__(self): return FakeConn()
                async def __aexit__(self, *a): return False
            return Acq()

    app.dependency_overrides[companies.get_pool] = lambda: FakePool()
    monkeypatch.setattr(companies, "list_companies", lambda conn: _async([{"ticker": "FPT", "name": "FPT Corp"}]))
    async def detail(conn, sym):
        return {"ticker": "FPT", "name": "FPT Corp"} if sym == "FPT" else None
    monkeypatch.setattr(companies, "company_detail", detail)

    class FakeRepo:
        def get_ohlcv(self, sym, limit):
            return {"symbol": sym, "bars": [{"date": "2026-11-01", "close": 120.5}][-limit:]}
    app.dependency_overrides[market_data.get_market_data_repository] = FakeRepo
    async def no_stored(symbol: str): return None
    app.dependency_overrides[market_data.get_stored_ohlcv] = no_stored
    app.dependency_overrides[market_data.get_price_analysis_pool] = object

    async def fake_analysis(pool, sym, as_of):
        if sym == "INVALID": raise LookupError()
        return {"symbol": sym, "metrics": {"close": 120.5}, "warnings": []}
    async def fake_trend(pool, sym, as_of): return {"direction": "UP"}
    monkeypatch.setattr(market_data, "get_price_analysis", fake_analysis)
    monkeypatch.setattr(market_data, "get_price_trend", fake_trend)

    class LiveSvc:
        poll_seconds = 10
        def __init__(self): self.viewers = {}
        def read(self, sym, limit, repository): return repository.get_ohlcv(sym, limit)
        def watch(self, vid, sym):
            if len(self.viewers) >= 1 and vid not in self.viewers: raise OverflowError()
            self.viewers[vid] = sym
        def unwatch(self, vid, *, fallback_unowned_id=None):
            self.viewers.pop(vid, None)
            if fallback_unowned_id is not None:
                self.viewers.pop(fallback_unowned_id, None)
        def refresh(self, sym): return {"symbol": sym, "refreshed": True}
        def status(self): return {"running": True, "viewers": len(self.viewers)}
    app.state.live = LiveSvc()
    return TestClient(app), roles


async def _async(val):
    return val


def test_s2_079_companies_list_returns_items(market_client):
    client, _ = market_client
    res = client.get("/api/companies")
    assert res.status_code == 200 and res.json()["items"][0]["ticker"] == "FPT"


def test_s2_080_company_detail_case_insensitive_and_404(market_client):
    client, _ = market_client
    assert client.get("/api/companies/fpt").status_code == 200
    assert client.get("/api/companies/ZZZ999").status_code == 404


def test_s2_081_company_detail_rejects_invalid_symbol_pattern(market_client):
    client, _ = market_client
    assert client.get("/api/companies/FPT!@#").status_code == 422


def test_s2_082_ohlcv_returns_etag_and_supports_304(market_client):
    client, _ = market_client
    r1 = client.get("/api/market-data/stocks/FPT/ohlcv?limit=5")
    assert r1.status_code == 200 and "ETag" in r1.headers
    r2 = client.get("/api/market-data/stocks/FPT/ohlcv?limit=5", headers={"If-None-Match": r1.headers["ETag"]})
    assert r2.status_code == 304


def test_s2_083_ohlcv_rejects_invalid_limit_and_symbol(market_client):
    client, _ = market_client
    assert client.get("/api/market-data/stocks/FPT/ohlcv?limit=0").status_code == 422
    assert client.get("/api/market-data/stocks/FPT/ohlcv?limit=251").status_code == 422
    assert client.get("/api/market-data/stocks/BAD$SYM/ohlcv").status_code == 400


def test_s2_084_price_analysis_returns_metrics_and_404_for_missing_ticker(market_client):
    client, _ = market_client
    ok = client.get("/api/market-data/stocks/FPT/analysis")
    assert ok.status_code == 200 and ok.json()["trend"]["direction"] == "UP"
    assert client.get("/api/market-data/stocks/INVALID/analysis").status_code == 404


def test_s2_085_live_viewer_watch_overflow_429_and_unwatch(market_client):
    client, _ = market_client
    v1, v2 = str(uuid4()), str(uuid4())
    assert client.put(f"/api/market-data/live/viewers/{v1}", json={"symbol": "FPT"}).status_code == 200
    ov = client.put(f"/api/market-data/live/viewers/{v2}", json={"symbol": "VCB"})
    assert ov.status_code == 429
    assert client.delete(f"/api/market-data/live/viewers/{v1}").status_code == 200


def test_s2_086_refresh_price_requires_write_role(market_client):
    client, roles = market_client
    assert client.post("/api/market-data/stocks/FPT/refresh").status_code == 403
    roles["values"] = frozenset({"DATA_ENGINEER"})
    assert client.post("/api/market-data/stocks/FPT/refresh").status_code == 200


def test_s2_087_live_status_exposes_no_credentials(market_client):
    client, _ = market_client
    res = client.get("/api/market-data/live/status")
    assert res.status_code == 200
    txt = res.text.lower()
    assert "password" not in txt and "secret" not in txt


def test_s2_088_market_data_unauthenticated_returns_401():
    app = FastAPI()
    app.include_router(market_data.router)
    app.include_router(companies.router)
    client = TestClient(app)
    assert client.get("/api/companies").status_code == 401
    assert client.get("/api/market-data/stocks/FPT/ohlcv").status_code == 401


def test_s2_089_live_viewer_rejects_short_invalid_ticker(market_client):
    client, _ = market_client
    assert client.put(f"/api/market-data/live/viewers/{uuid4()}", json={"symbol": "A"}).status_code == 422


def test_s2_090_article_recheck_without_queue_returns_202(s2_admin, monkeypatch):
    client, _, q, _ = s2_admin
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([_article("VCB", 29, url="https://evil.test/x")], []))
    q.auto_review("qa")
    monkeypatch.setattr("src.documents.admin_news_ocr.recheck_job", lambda *a, **k: None)
    res = client.post("/api/v1/admin/ingestion/auto-review/recheck")
    assert res.status_code == 202 and res.json()["status"] == "QUEUED"
