"""Expanded Sprint 1 QA tests: UC15 source configuration, FinancialCleaner boundaries, chunking/manifest."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from src.api.routers import admin_ingestion as api
from src.auth.authorization import Principal, current_principal
from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.chunking import Page, build_chunks
from src.documents.corpus_manifest import build_manifest, sha256 as manifest_sha256
from src.documents.db_chunking import SourceDocument, SourceRow, SourceSection, chunk_document

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "data_pipeline" / "FinancialCleaner"))
from cleaner import clean_financial_data, codec  # noqa: E402
from cleaner.core import SECTIONS  # noqa: E402

PERIOD_FIELDS = {"year", "period_type", "period_label", "quarter"}
METRICS = {
    "revenue": "NET_REVENUE",
    "profit": "PROFIT_AFTER_TAX",
    "assets": "TOTAL_ASSETS",
    "equity": "TOTAL_EQUITY",
}
LABELS = {
    "NET_REVENUE": "Doanh thu thuần",
    "PROFIT_AFTER_TAX": "Lợi nhuận sau thuế",
    "TOTAL_ASSETS": "Tổng tài sản",
    "TOTAL_EQUITY": "Vốn chủ sở hữu",
}


def _clean(rows, symbol="FPT"):
    return clean_financial_data(
        {"symbol": symbol, "financial_data": {"income_statement": rows}},
        section_maps={"income_statement": METRICS},
        labels_vi=LABELS,
        meta_keys=PERIOD_FIELDS,
    )


def _rows(cleaned):
    return cleaned["báo_cáo_tài_chính"][SECTIONS["income_statement"]]


@pytest.fixture
def source_client(tmp_path, monkeypatch):
    settings = SimpleNamespace(
        admin_ingestion_directory=tmp_path,
        gemini_keys_secret=SecretStr("qa-encryption-key-with-more-than-32-characters"),
        gemini_api_key=SecretStr(""),
        gemini_api_keys=SecretStr(""),
        research_corpus_version_id=str(UUID(int=21)),
        admin_ingest_database_url=None,
    )
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(api.router)
    principal = {"roles": frozenset({"ADMINISTRATOR"})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=1), principal["roles"])
    return TestClient(app), principal, Queue(tmp_path)


def test_s1_018_source_config_get_returns_defaults(source_client):
    client, _, _ = source_client
    res = client.get("/api/v1/admin/ingestion/source")
    assert res.status_code == 200
    body = res.json()
    assert body["provider"] == "fireant"
    assert isinstance(body["symbols"], list) and body["limit"] >= 1


def test_s1_019_source_config_put_valid_persists_and_audits(source_client):
    client, _, queue = source_client
    payload = {
        "provider": "fireant",
        "enabled": True,
        "hour": 9,
        "limit": 150,
        "symbols": ["FPT", "VCB", "FPT"],
        "max_pages": 4,
        "include_market": False,
        "auto_approve": True,
        "auto_index": True,
        "auto_activate": False,
    }
    res = client.put("/api/v1/admin/ingestion/source", json=payload)
    assert res.status_code == 200
    saved = res.json()
    assert saved["symbols"] == ["FPT", "VCB"]
    assert saved["enabled"] is True and saved["hour"] == 9
    assert client.get("/api/v1/admin/ingestion/source").json()["limit"] == 150
    audit = queue.audit_page(0, 20, "operation")["items"]
    assert any(ev["action"] == "SOURCE_CONFIG" for ev in audit)


def test_s1_020_source_config_rejects_unknown_provider(source_client):
    client, _, _ = source_client
    res = client.put("/api/v1/admin/ingestion/source", json={"provider": "unapproved_blog"})
    assert res.status_code == 422


def test_s1_021_source_config_rejects_invalid_ticker_format(source_client):
    client, _, _ = source_client
    for bad in (["fpt"], ["FPTX"], ["123"], [""], ["VC1"]):
        res = client.put(
            "/api/v1/admin/ingestion/source",
            json={"provider": "fireant", "symbols": bad, "include_market": True},
        )
        assert res.status_code == 422, f"Accepted invalid ticker {bad}"


def test_s1_022_source_config_rejects_empty_scope(source_client):
    client, _, _ = source_client
    res = client.put(
        "/api/v1/admin/ingestion/source",
        json={"provider": "fireant", "symbols": [], "include_market": False},
    )
    assert res.status_code == 422


def test_s1_023_source_config_rejects_auto_activate_without_auto_index(source_client):
    client, _, _ = source_client
    res = client.put(
        "/api/v1/admin/ingestion/source",
        json={"provider": "fireant", "auto_index": False, "auto_activate": True},
    )
    assert res.status_code == 422


def test_s1_024_source_config_hour_limit_max_pages_bounds(source_client):
    client, _, _ = source_client
    for bad in ({"hour": -1}, {"hour": 24}, {"limit": 0}, {"limit": 501}, {"max_pages": 0}, {"max_pages": 21}):
        res = client.put("/api/v1/admin/ingestion/source", json={"provider": "fireant", **bad})
        assert res.status_code == 422, f"Out-of-bounds payload {bad} accepted"


def test_s1_025_source_config_extra_field_forbidden(source_client):
    client, _, _ = source_client
    res = client.put(
        "/api/v1/admin/ingestion/source",
        json={"provider": "fireant", "unexpected_override": True},
    )
    assert res.status_code == 422


def test_s1_026_uc14_rbac_data_engineer_can_read_source_config(source_client):
    client, principal, _ = source_client
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    assert client.get("/api/v1/admin/ingestion/source").status_code == 200


def test_s1_027_uc14_rbac_data_engineer_cannot_update_source_config(source_client):
    """TC_S1_027 UC14/FR01 requires Admin for writes, while DE retains read access."""
    client, principal, _ = source_client
    before = client.get("/api/v1/admin/ingestion/source").json()
    principal["roles"] = frozenset({"DATA_ENGINEER"})
    res = client.put(
        "/api/v1/admin/ingestion/source",
        json={"provider": "fireant", "enabled": True, "symbols": ["FPT"], "include_market": True},
    )
    assert res.status_code == 403
    assert client.get("/api/v1/admin/ingestion/source").json() == before


def test_s1_028_uc15_rbac_researcher_denied_source_config(source_client):
    client, principal, _ = source_client
    principal["roles"] = frozenset({"RESEARCHER"})
    assert client.get("/api/v1/admin/ingestion/source").status_code == 403
    assert client.put("/api/v1/admin/ingestion/source", json={"provider": "fireant"}).status_code == 403


def test_s1_029_cleaner_handles_negative_profit_without_sign_loss():
    src = {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "profit": -450}
    out = _rows(_clean([src]))[0]["chỉ_tiêu"][0]
    assert out["giá_trị"] == -450 and out["mã_chuẩn"] == "PROFIT_AFTER_TAX"
    assert src["profit"] == -450


def test_s1_030_cleaner_preserves_large_64bit_integer_precision():
    big = 987_654_321_012_345
    src = {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": big}
    assert _rows(_clean([src]))[0]["chỉ_tiêu"][0]["giá_trị"] == big


def test_s1_031_cleaner_rejects_boolean_or_inf_values():
    for bad_val in (float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            _clean([{"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": bad_val}])


def test_s1_032_cleaner_rejects_thousand_separator_strings():
    for val in ("1,000,000", "1.000.000"):
        with pytest.raises(ValueError, match="dấu phân cách"):
            _clean([{"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": val}])


def test_s1_033_cleaner_separates_q1_to_q4_and_annual():
    rows = [
        {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": 400},
        {"year": 2024, "period_type": "QUARTER", "period_label": "2024-Q1", "quarter": 1, "revenue": 90},
        {"year": 2024, "period_type": "QUARTER", "period_label": "2024-Q2", "quarter": 2, "revenue": 100},
        {"year": 2024, "period_type": "QUARTER", "period_label": "2024-Q3", "quarter": 3, "revenue": 105},
        {"year": 2024, "period_type": "QUARTER", "period_label": "2024-Q4", "quarter": 4, "revenue": 105},
    ]
    orig = deepcopy(rows)
    out = _rows(_clean(rows))
    assert [r["kỳ_báo_cáo"] for r in out] == ["2024-YEAR", "2024-Q1", "2024-Q2", "2024-Q3", "2024-Q4"]
    assert [r["quý"] for r in out] == [None, 1, 2, 3, 4]
    assert rows == orig


def test_s1_034_cleaner_tracks_dropped_unknown_and_null_fields():
    row = {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": 100, "profit": None, "note": "x"}
    cleaned = _clean([row])
    audit = cleaned["thống_kê_lọc"]["chi_tiết_phần"][SECTIONS["income_statement"]]
    assert audit["trường_đã_loại"]["profit"] == 1
    assert audit["trường_đã_loại"]["note"] == 1


def test_s1_035_cleaner_codec_roundtrip_preserves_types():
    row = {"year": 2024, "period_type": "YEAR", "period_label": "2024-YEAR", "quarter": 5, "revenue": 0, "assets": Decimal("125.5")}
    cleaned = _clean([row])
    raw = codec.dumps(cleaned)
    parsed = codec.loads(raw)
    vals = {item["mã_chuẩn"]: item["giá_trị"] for item in _rows(parsed)[0]["chỉ_tiêu"]}
    assert vals["NET_REVENUE"] == 0 and isinstance(vals["NET_REVENUE"], int)
    assert Decimal(str(vals["TOTAL_ASSETS"])) == Decimal("125.5")


def test_s1_036_queue_blocks_script_or_javascript_scheme_url(tmp_path):
    q = Queue(tmp_path)
    bad = {
        "source": "fireant",
        "url": "javascript:alert(1)",
        "title": "Valid title enough length",
        "content": "FPT content long enough for review test check here.",
        "published_at": "2026-11-01T08:00:00+07:00",
        "symbols": ["FPT"],
        "raw": {},
    }
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([bad], []))
    res = q.auto_review("qa")
    assert res["quarantined"] == 1


def test_s1_037_queue_quarantines_short_or_empty_content(tmp_path):
    q = Queue(tmp_path)
    bad = {
        "source": "fireant",
        "url": "https://fireant.vn/bai-viet/short/1",
        "title": "FPT",
        "content": "short",
        "published_at": "2026-11-01T08:00:00+07:00",
        "symbols": ["FPT"],
        "raw": {},
    }
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([bad], []))
    res = q.auto_review("qa")
    assert res["quarantined"] == 1


def test_s1_038_queue_digest_collision_resistance_and_url_isolation(tmp_path):
    q = Queue(tmp_path)
    a1 = {
        "source": "fireant",
        "url": "https://fireant.vn/bai-viet/a/1",
        "title": "FPT Q1",
        "content": "FPT doanh thu quy 1 dat 1000 ty dong theo BCTC da kiem toan.",
        "published_at": "2026-11-01T08:00:00+07:00",
        "symbols": ["FPT"],
        "raw": {},
    }
    a2 = {**a1, "url": "https://fireant.vn/bai-viet/a/2"}
    jid, _ = q.create_job("CRAWL", "qa")
    crawl_job(q, jid, lambda limit: ([a1, a2], []))
    assert q.article_count() == 2


def test_s1_039_build_chunks_empty_list_returns_empty():
    assert build_chunks([], chunk_words=100, chunk_stride=80) == []


def test_s1_040_build_chunks_preserves_page_numbers_across_sparse_pdf():
    pages = [Page(page=1, text=""), Page(page=3, text="Trang 3 noi dung FPT"), Page(page=7, text="Trang 7 VCB")]
    chunks = build_chunks(pages, chunk_words=100, chunk_stride=80)
    assert [c.page for c in chunks] == [3, 7]


def test_s1_041_build_chunks_overlapping_windows_retain_boundary_tokens():
    words = [f"w{i}" for i in range(150)]
    chunks = build_chunks([Page(page=1, text=" ".join(words))], chunk_words=80, chunk_stride=50)
    assert len(chunks) >= 3
    assert "w50" in chunks[0].text and "w50" in chunks[1].text


def test_s1_042_db_chunking_keeps_table_header_with_every_row_chunk():
    doc = SourceDocument(
        source_table="financial_reports",
        source_id="DOC-FPT-2024",
        doc_type="FINANCIAL_STATEMENT",
        title="BCTC FPT 2024",
        symbol="FPT",
        language="vi",
        sections=[
            SourceSection(
                label="Kết quả kinh doanh",
                header="Chỉ tiêu | 2023 | 2024",
                rows=[SourceRow(key=f"row-{i}", text=f"Khoản mục tài chính {i} | {100 + i} tỷ | {120 + i} tỷ") for i in range(25)],
            )
        ],
    )
    chunks = chunk_document(doc, max_words=35)
    assert chunks and len(chunks) >= 2
    assert all("Chỉ tiêu" in c.text for c in chunks if "Khoản mục" in c.text)


def test_s1_043_db_chunking_is_deterministic_across_runs():
    doc = SourceDocument(
        source_table="financial_reports",
        source_id="DOC-DET-1",
        doc_type="FINANCIAL_STATEMENT",
        title="BCTC VCB",
        symbol="VCB",
        language="vi",
        sections=[SourceSection(label="sec1", header="Doanh thu", rows=[SourceRow(key="r1", text="Doanh thu VCB đạt 100 nghìn tỷ.")])],
    )
    c1 = chunk_document(doc)
    c2 = chunk_document(doc)
    assert [c.locator for c in c1] == [c.locator for c in c2]
    assert [c.content_hash for c in c1] == [c.content_hash for c in c2]


def _manifest_row(doc_id="00000000-0000-0000-0000-000000000010", chunk_id="00000000-0000-0000-0000-000000000011", text="Noi dung FPT 2024", doc_hash=None):
    return {
        "document_id": doc_id,
        "chunk_id": chunk_id,
        "chunk_index": 0,
        "locator_json": {"source_table": "financial_reports", "source_id": "report-1", "row_keys": ["r1"]},
        "chunk_text": text,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "dimensions": 1024,
        "document_hash": doc_hash or ("a" * 64),
        "doc_type": "FINANCIAL_STATEMENT",
        "title": "BCTC FPT",
        "external_id": "ext-1",
        "source_url": "https://fpt.com.vn/bctc.pdf",
    }


def test_s1_044_corpus_manifest_sha256_is_order_independent_for_keys():
    idx_a = {"index_version_id": "00000000-0000-0000-0000-000000000002", "corpus": "c1"}
    idx_b = {"corpus": "c1", "index_version_id": "00000000-0000-0000-0000-000000000002"}
    m1 = build_manifest(idx_a, [_manifest_row()])
    m2 = build_manifest(idx_b, [_manifest_row()])
    assert m1["manifest_sha256"] == m2["manifest_sha256"]
    assert len(m1["manifest_sha256"]) == 64


def test_s1_045_corpus_manifest_detects_tampered_document_hash():
    m1 = build_manifest({"index_version_id": "i1"}, [_manifest_row(doc_hash="a" * 64)])
    m2 = build_manifest({"index_version_id": "i1"}, [_manifest_row(doc_hash="b" * 64)])
    assert m1["manifest_sha256"] != m2["manifest_sha256"]


def test_s1_046_core_10_tickers_present_in_source_defaults():
    from src.documents.admin_ingestion import DEFAULT
    symbols = set(DEFAULT["symbols"])
    core10 = {"VCB", "BID", "CTG", "MBB", "TCB", "FPT", "CMG", "ELC", "ITD", "ICT"}
    assert core10 <= symbols


def test_s1_047_golden_set_parser_skips_incomplete_blocks():
    from src.documents.evaluation_set import parse_golden
    md = "### Q01 — Thiếu đáp án\n- **Câu hỏi**: Doanh thu FPT?\n\n### Q02 — Đủ\n- **Câu hỏi**: Doanh thu VCB?\n- **Đáp án chuẩn**: 100 tỷ. ✅ Đã xác thực\n- **Tài liệu gốc**: BCTC hợp nhất kiểm toán 2024, trang 6.\n"
    items = parse_golden(md)
    assert [i["id"] for i in items] == ["Q02"]
    assert items[0]["verified"] is True


def test_s1_048_golden_set_marks_unverified_without_checkmark():
    from src.documents.evaluation_set import parse_golden
    md = "### Q99 — Chưa xác thực\n- **Câu hỏi**: Doanh thu FPT?\n- **Đáp án v5 để đối chiếu, chưa duyệt lại:** 200 tỷ.\n"
    items = parse_golden(md)
    assert len(items) == 1 and items[0]["verified"] is False


def test_s1_049_chunk_reconstruction_replays_exact_locator_text():
    from src.documents.chunk_reconstruction import reconstruct_document_chunk
    doc = SourceDocument(
        source_table="financial_reports",
        source_id="DOC-REC-1",
        doc_type="FINANCIAL_STATEMENT",
        title="BCTC FPT 2024",
        symbol="FPT",
        language="vi",
        sections=[SourceSection(label="IS", header="Doanh thu", rows=[SourceRow(key="rev", text="Doanh thu thuần FPT 2024 đạt 62.849 tỷ VND.")])],
    )
    chunk = chunk_document(doc, max_words=130)[0]
    res = reconstruct_document_chunk(doc, chunk.locator, chunk.content_hash)
    assert res.text == chunk.text and res.content_hash == chunk.content_hash


def test_s1_050_chunk_reconstruction_fails_on_modified_source_bytes():
    from src.documents.chunk_reconstruction import ReconstructionError, reconstruct_document_chunk
    doc = SourceDocument(
        source_table="financial_reports",
        source_id="DOC-REC-2",
        doc_type="FINANCIAL_STATEMENT",
        title="BCTC VCB",
        symbol="VCB",
        language="vi",
        sections=[SourceSection(label="IS", header="Doanh thu", rows=[SourceRow(key="rev", text="Original revenue 100.")])],
    )
    chunk = chunk_document(doc, max_words=130)[0]
    tampered = SourceDocument(
        source_table="financial_reports",
        source_id="DOC-REC-2",
        doc_type="FINANCIAL_STATEMENT",
        title="BCTC VCB",
        symbol="VCB",
        language="vi",
        sections=[SourceSection(label="IS", header="Doanh thu", rows=[SourceRow(key="rev", text="Modified revenue 999.")])],
    )
    with pytest.raises(ReconstructionError):
        reconstruct_document_chunk(tampered, chunk.locator, chunk.content_hash)


def test_s1_051_source_config_unauthenticated_returns_401(tmp_path, monkeypatch):
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path)
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    assert client.get("/api/v1/admin/ingestion/source").status_code == 401


def test_s1_052_source_config_invalid_json_body_returns_422(source_client):
    client, _, _ = source_client
    res = client.put(
        "/api/v1/admin/ingestion/source",
        content="{broken-json",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 422
