"""Tests for read-only OCR rule pre-check and optional AI OCR review helper."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_ingestion as admin_router
from src.auth.authorization import Principal
from src.documents.admin_ingestion import Queue
from src.documents.ocr_precheck import ai_review_ocr, analyze_ocr_payload


def _ocr_payload(pages):
    return {
        "source": "fireant",
        "title": "FPT công bố báo cáo tài chính hợp nhất năm 2025",
        "url": "https://fireant.vn/bai-viet/fpt-bctc-2025/123456",
        "published_at": "2026-03-31T08:00:00+07:00",
        "symbols": ["FPT"],
        "content": "\n\n".join(p["text"] for p in pages),
        "extraction": {
            "parent_article_id": "parent-1",
            "engine": "annual_reports/OCR_annuals.py",
            "requires_review": True,
            "files": [{"name": "fpt_2025.pdf", "pages": pages}],
        },
    }


def test_rule_precheck_clean_pdf_text_has_zero_false_positives():
    payload = _ocr_payload(
        [
            {
                "page_number": 1,
                "method": "pdf_text",
                "text": (
                    "Báo cáo tài chính hợp nhất năm 2025 ngày 31.12.2025 của Công ty Cổ phần FPT.\n"
                    "Mục 1.2.3 Doanh thu thuần đạt 70.112.825,10 triệu VND và lợi nhuận sau thuế 9,420,100.50 triệu VND.\n"
                    "Chi phí lãi vay (450.200) triệu VND đã được kiểm toán đầy đủ."
                ),
            }
        ]
    )
    res = analyze_ocr_payload(payload)
    assert res is not None
    assert res["total_pages"] == 1
    assert res["pdf_text_pages"] == 1
    assert res["tesseract_pages"] == 0
    assert res["total_issues"] == 0
    assert res["findings"] == []


def test_rule_precheck_flags_all_four_ocr_error_categories():
    payload = _ocr_payload(
        [
            {
                "page_number": 1,
                "method": "tesseract",
                "text": (
                    "Công ty Cé phần FPT công bố Bao cao thuong nien với lỗi ký tự  và Ãª.\n"
                    "Doanh thu thuần: 1O0 tỷ VND, chi phí (45.200 triệu và tổng 12,34,567 triệu VND."
                ),
            },
            {
                "page_number": 2,
                "method": "tesseract",
                "text": "Trang scan mờ ngắn",
            },
        ]
    )
    res = analyze_ocr_payload(payload)
    assert res is not None
    assert res["tesseract_pages"] == 2
    categories = {f["category"] for f in res["findings"]}
    assert {"broken_chars", "missing_diacritics", "suspect_number", "low_text_page"} <= categories
    assert res["high_count"] >= 3
    assert any("1O0" in t for t in res["highlight_terms"])
    assert any("12,34,567" in t for t in res["highlight_terms"])


def test_rule_precheck_returns_none_without_extraction():
    assert analyze_ocr_payload({"title": "Normal article", "content": "Nội dung bình thường"}) is None


class _FakeProvider:
    def __init__(self, payload):
        self._payload = payload

    async def count_tokens(self, request):
        return 120

    async def generate(self, request):
        return {
            "payload": self._payload,
            "model_version": "gemini-2.5-flash-test",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
        }


def test_ai_review_ocr_returns_read_only_findings_and_caps_items():
    payload = _ocr_payload(
        [
            {
                "page_number": 1,
                "method": "tesseract",
                "text": "Doanh thu thuần: 1O0 tỷ VND. Tổng tài sản: 500 tỷ VND.",
            }
        ]
    )
    fake = _FakeProvider(
        {
            "summary": "Có 1 con số nghi lỗi OCR cần kiểm tra lại.",
            "findings": [
                {
                    "location": "Trang 1",
                    "excerpt": "Doanh thu thuần: 1O0 tỷ VND",
                    "issue": "Chữ O lẫn trong số 1O0, có thể là 100.",
                    "severity": "high",
                }
            ]
            * 10,
        }
    )
    res = asyncio.run(ai_review_ocr(payload, provider=fake))
    assert res["model"] == "gemini-2.5-flash-test"
    assert len(res["findings"]) == 6
    assert res["findings"][0]["severity"] == "high"
    assert "không" in res["note"].lower() or "tự bấm duyệt" in res["note"].lower()


def test_admin_endpoints_attach_rule_precheck_and_never_auto_approve(tmp_path, monkeypatch):
    monkeypatch.setenv("FINMIND_ADMIN_STATE_BACKEND", "sqlite")
    q = Queue(tmp_path)
    ocr_art_id = str(uuid.uuid4())
    plain_art_id = str(uuid.uuid4())
    ocr_payload = _ocr_payload(
        [
            {
                "page_number": 1,
                "method": "tesseract",
                "text": "Doanh thu thuần đạt 1O0 tỷ VND và lợi nhuận chưa rõ đơn vị tại Công ty Cé phần FPT.",
            }
        ]
    )
    plain_payload = {
        "source": "fireant",
        "title": "Tin thường không OCR",
        "url": "https://fireant.vn/bai-viet/tin-thuong/999",
        "published_at": "2026-03-31T08:00:00+07:00",
        "symbols": ["FPT"],
        "content": "Đây là bài tin tức bình thường không có tệp đính kèm hay hình ảnh cần trích xuất OCR.",
    }
    with q.connect() as c:
        c.execute(
            "INSERT INTO articles(id,job_id,digest,payload,status,created_at) VALUES(?,?,?,?,?,?)",
            (ocr_art_id, "job-1", "dig-ocr-1", admin_router.DEFAULT and __import__("json").dumps(ocr_payload), "PENDING", "2026-03-31T08:00:00Z"),
        )
        c.execute(
            "INSERT INTO articles(id,job_id,digest,payload,status,created_at) VALUES(?,?,?,?,?,?)",
            (plain_art_id, "job-1", "dig-plain-1", __import__("json").dumps(plain_payload), "PENDING", "2026-03-31T08:00:00Z"),
        )

    app = FastAPI()
    app.include_router(admin_router.router)
    admin_principal = Principal(uuid.uuid4(), frozenset({"ADMINISTRATOR"}))
    app.dependency_overrides[admin_router.access] = lambda: admin_principal
    app.dependency_overrides[admin_router.data_ops] = lambda: admin_principal
    monkeypatch.setattr(admin_router, "queue", lambda: q)
    fake_provider = _FakeProvider(
        {
            "summary": "Nghi lỗi chữ O trong con số doanh thu.",
            "findings": [
                {
                    "location": "Trang 1",
                    "excerpt": "1O0 tỷ VND",
                    "issue": "Ký tự O nằm giữa hai chữ số.",
                    "severity": "high",
                }
            ],
        }
    )
    from src.b1_answering.core.policy import Limits

    monkeypatch.setattr(admin_router, "_ocr_ai_provider", lambda: (fake_provider, Limits.load()))

    client = TestClient(app)

    # 1. GET OCR article automatically includes deterministic ocr_precheck
    r_ocr = client.get(f"/api/v1/admin/ingestion/articles/{ocr_art_id}")
    assert r_ocr.status_code == 200
    body = r_ocr.json()
    assert body["ocr_precheck"]["total_issues"] >= 2

    # 2. GET plain article omits ocr_precheck
    r_plain = client.get(f"/api/v1/admin/ingestion/articles/{plain_art_id}")
    assert r_plain.status_code == 200
    assert "ocr_precheck" not in r_plain.json()

    # 3. POST /ocr-precheck rejects plain article with 409
    r_plain_ai = client.post(f"/api/v1/admin/ingestion/articles/{plain_art_id}/ocr-precheck")
    assert r_plain_ai.status_code == 409
    assert r_plain_ai.json()["detail"] == "OCR_EXTRACTION_REQUIRED"

    # 4. POST /ocr-precheck succeeds for OCR article, keeps status PENDING, and writes audit
    r_ai = client.post(f"/api/v1/admin/ingestion/articles/{ocr_art_id}/ocr-precheck")
    assert r_ai.status_code == 200
    ai_body = r_ai.json()
    assert ai_body["ai_precheck"]["findings"][0]["excerpt"] == "1O0 tỷ VND"
    assert q.article(ocr_art_id)["status"] == "PENDING"
    audit_actions = [ev["action"] for ev in q.audit_page(0, 10)["items"]]
    assert "OCR_AI_PRECHECK" in audit_actions
