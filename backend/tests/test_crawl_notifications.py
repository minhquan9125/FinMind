"""Unit tests for admin crawl & corpus email notifications."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import smtplib
from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from src.api.routers import admin_ingestion as api
from src.auth import email_service
from src.auth.authorization import Principal
from src.documents import crawl_notifications
from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.admin_pipeline import run_full


ADMIN_EMAILS = ["admin.alpha@finmind.vn", "admin.beta@finmind.vn"]
CORPUS_ID = "11111111-2222-3333-4444-555555555555"


def make_smtp_settings(
    tmp_path=None,
    *,
    smtp_username: str = "noreply@finmind.vn",
    smtp_password: str = "app-password-secret-xyz",
    smtp_from: str = "FinMind Ops <noreply@finmind.vn>",
    writer_url: str | None = "postgresql://writer/finmind",
):
    return SimpleNamespace(
        admin_ingestion_directory=tmp_path,
        admin_ingest_database_url=SecretStr(writer_url) if writer_url else None,
        admin_state_backend="sqlite",
        research_corpus_version_id="33d33730-0f0a-5274-a7f8-8d32a6be07e8",
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_username=smtp_username,
        smtp_password=SecretStr(smtp_password),
        smtp_from=smtp_from,
    )


def valid_fireant_article(post_id: int = 1001, symbol: str = "FPT") -> dict:
    return {
        "source": "fireant",
        "url": f"https://fireant.vn/bai-viet/tin-kiem-thu/{post_id}",
        "title": f"{symbol}: Báo cáo kết quả hoạt động kinh doanh quý mới #{post_id}",
        "content": (
            "Doanh nghiệp công bố báo cáo kết quả hoạt động kinh doanh với doanh thu "
            "và lợi nhuận tăng trưởng tích cực trong kỳ kế toán vừa qua. "
        )
        * 5,
        "published_at": "2026-11-05T08:30:00+07:00",
        "symbols": [symbol],
        "raw": {"postID": post_id, "type": 1},
    }


class FakeAdminPool:
    def __init__(self, emails: list[str]):
        self.emails = emails
        self.queries: list[str] = []

    @asynccontextmanager
    async def acquire(self):
        pool = self

        class Conn:
            async def fetch(self, sql: str):
                pool.queries.append(sql)
                return [{"email": addr} for addr in pool.emails]

        yield Conn()


class SMTPRecorder:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.sent_messages = []
        self.logins: list[tuple[str, str]] = []
        self.started_tls = 0

    def __call__(self, host: str, port: int, timeout: int = 20):
        recorder = self

        class Session:
            def __enter__(self):
                if isinstance(recorder.error, OSError):
                    raise recorder.error
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def starttls(self):
                recorder.started_tls += 1

            def login(self, username: str, password: str):
                if recorder.error is not None:
                    raise recorder.error
                recorder.logins.append((username, password))

            def send_message(self, message):
                if recorder.error is not None:
                    raise recorder.error
                recorder.sent_messages.append(message)

        return Session()


def _message_bodies(msg) -> tuple[str, str]:
    plain = msg.get_body(preferencelist=("plain",)).get_content()
    html_part = msg.get_body(preferencelist=("html",))
    html_text = html_part.get_content() if html_part is not None else ""
    return plain, html_text


def test_recipient_lookup_queries_administrators_and_falls_back_gracefully(monkeypatch, tmp_path):
    cfg = make_smtp_settings(tmp_path, smtp_username="fallback.admin@finmind.vn")
    pool = FakeAdminPool(
        [
            "admin.team.20261105@finmind.test",
            "  admin.b@finmind.vn ",
            "admin.a@finmind.vn",
            "ADMIN.A@finmind.vn",
        ]
    )

    recipients = crawl_notifications.get_admin_recipient_emails(pool=pool, settings=cfg)
    assert recipients == ["admin.b@finmind.vn", "admin.a@finmind.vn"]
    assert any("ADMINISTRATOR" in q and "public.users" in q for q in pool.queries)

    async_recipients = asyncio.run(
        crawl_notifications.get_admin_recipient_emails_async(pool=pool, settings=cfg)
    )
    assert async_recipients == ["admin.b@finmind.vn", "admin.a@finmind.vn"]

    # Empty result or uninitialized/mocked pool falls back to [settings.smtp_username]
    empty_pool = FakeAdminPool([])
    assert crawl_notifications.get_admin_recipient_emails(pool=empty_pool, settings=cfg) == [
        "fallback.admin@finmind.vn"
    ]
    monkeypatch.setattr(
        crawl_notifications,
        "get_pool",
        lambda: (_ for _ in ()).throw(RuntimeError("Database pool is not initialized")),
    )
    assert crawl_notifications.get_admin_recipient_emails(settings=cfg) == [
        "fallback.admin@finmind.vn"
    ]

    # Invalid/empty smtp_username yields empty list cleanly
    blank_cfg = make_smtp_settings(tmp_path, smtp_username="")
    assert crawl_notifications.get_admin_recipient_emails(settings=blank_cfg) == []


def test_successful_pipeline_crawl_and_corpus_activation_notifies_all_admins_once(
    tmp_path, monkeypatch
):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    q.config(
        {
            **q.config(),
            "auto_approve": True,
            "auto_index": True,
            "auto_activate": True,
        }
    )
    crawl_id, _ = q.create_job("CRAWL", "scheduler", daily_key="fireant:2026-12-04")

    def fake_index_fn(queue_obj, index_ident, _settings):
        queue_obj.update_job(
            index_ident,
            "ACTIVE",
            phase="PUBLISHED_NEW_VERSION",
            corpus_version_id=CORPUS_ID,
            shared_chunk_count=42,
        )
        queue_obj.indexed(index_ident)

    summary = run_full(
        q,
        crawl_id,
        cfg,
        collector=lambda limit: ([valid_fireant_article(2001), valid_fireant_article(2002)], []),
        index_fn=fake_index_fn,
    )

    assert summary["index_status"] == "ACTIVE"
    # Must fire ONCE for the combined crawl + follow-up corpus run (never duplicated!)
    assert len(recorder.sent_messages) == 1

    msg = recorder.sent_messages[0]
    assert msg["To"] == ", ".join(ADMIN_EMAILS)
    assert "[CẢNH BÁO]" not in msg["Subject"]
    assert "FireAnt" in msg["Subject"]
    assert "2 bài mới" in msg["Subject"]

    plain, html_body = _message_bodies(msg)
    for body in (plain, html_body):
        assert "GMT+7" in body
        assert "FireAnt" in body
        assert "scheduler" in body
        assert "2 thu thập" in body
        assert "Đã duyệt: 2" in body
        assert "ĐÃ KÍCH HOẠT LÊN CORPUS" in body
        assert CORPUS_ID not in body
        assert str(crawl_id) not in body
        assert "Job ID" not in body


def test_crawl_failure_sends_sanitized_alert_email_to_admins(tmp_path, monkeypatch):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    crawl_id, _ = q.create_job("CRAWL", "operator-admin")

    def failing_collector(_limit):
        raise RuntimeError("FireAnt timeout via postgresql://db_admin:topsecret@internal-host/prod")

    crawl_job(q, crawl_id, failing_collector)

    assert q.get_job(crawl_id)["status"] == "FAILED"
    assert len(recorder.sent_messages) == 1

    msg = recorder.sent_messages[0]
    assert msg["Subject"].startswith("[CẢNH BÁO]")
    assert msg["To"] == ", ".join(ADMIN_EMAILS)

    plain, html_body = _message_bodies(msg)
    assert "FAILED" in plain
    assert "THẤT BẠI" in plain
    assert "topsecret" not in plain
    assert "topsecret" not in html_body


def test_quarantined_new_articles_block_corpus_and_trigger_alert_email(tmp_path, monkeypatch):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    q.config(
        {
            **q.config(),
            "auto_approve": True,
            "auto_index": True,
            "auto_activate": True,
        }
    )
    crawl_id, _ = q.create_job("CRAWL", "scheduler")

    # Article has short/invalid content so auto-review quarantines it (0 approved!)
    bad_article = {
        **valid_fireant_article(3001),
        "content": "Nội dung quá ngắn",
    }

    summary = run_full(q, crawl_id, cfg, collector=lambda limit: ([bad_article], []))
    assert summary["skipped"] == "NO_APPROVED_ARTICLES"
    assert len(recorder.sent_messages) == 1

    msg = recorder.sent_messages[0]
    assert msg["Subject"].startswith("[CẢNH BÁO]")
    plain, html_body = _message_bodies(msg)
    assert "0 bài vượt qua kiểm duyệt tự động" in plain
    assert "CHƯA ĐƯA LÊN CORPUS" in plain
    assert "CHƯA ĐƯA LÊN CORPUS" in html_body


def test_followup_index_or_activation_failure_sends_single_alert_email(tmp_path, monkeypatch):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    q.config(
        {
            **q.config(),
            "auto_approve": True,
            "auto_index": True,
            "auto_activate": True,
        }
    )
    crawl_id, _ = q.create_job("CRAWL", "scheduler")

    def failing_index_fn(queue_obj, index_ident, _settings):
        queue_obj.update_job(
            index_ident,
            "FAILED",
            phase="WRITING_INDEX",
            error="SHARED_BASE_CHANGED_REBUILD_REQUIRED",
        )

    summary = run_full(
        q,
        crawl_id,
        cfg,
        collector=lambda limit: ([valid_fireant_article(4001)], []),
        index_fn=failing_index_fn,
    )
    assert summary["index_status"] == "FAILED"
    assert len(recorder.sent_messages) == 1

    msg = recorder.sent_messages[0]
    assert msg["Subject"].startswith("[CẢNH BÁO]")
    plain, _ = _message_bodies(msg)
    assert "LỖI CẬP NHẬT CORPUS" in plain
    assert "SHARED_BASE_CHANGED_REBUILD_REQUIRED" in plain


def test_router_standalone_index_and_activate_failures_alert_admins(tmp_path, monkeypatch):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(api, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    c_id, _ = q.create_job("CRAWL", "admin")
    crawl_job(q, c_id, lambda limit: ([valid_fireant_article(5001)], []), notify=False)
    aid = q.articles()[0]["id"]
    q.review(aid, "APPROVED", "Đã kiểm tra nội dung nguồn.", "admin")

    def fake_failing_index_job(queue_obj, ident, _settings):
        queue_obj.update_job(ident, "FAILED", phase="EMBEDDING", error="EmbeddingProviderError")

    monkeypatch.setattr(api, "index_job", fake_failing_index_job)

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.access] = lambda: Principal(
        UUID(int=9), frozenset({"ADMINISTRATOR"})
    )

    with TestClient(app) as client:
        resp = client.post("/api/v1/admin/ingestion/index", json={"article_ids": [aid]})
        assert resp.status_code == 202
        idx_job_id = resp.json()["job_id"]
        assert len(recorder.sent_messages) == 1
        assert recorder.sent_messages[0]["Subject"].startswith("[CẢNH BÁO]")
        plain, _ = _message_bodies(recorder.sent_messages[0])
        assert "EmbeddingProviderError" in plain

        # Activation endpoint failure also alerts admins and preserves 409 HTTP error
        act_resp = client.post(f"/api/v1/admin/ingestion/jobs/{idx_job_id}/activate")
        assert act_resp.status_code == 409
        assert act_resp.json()["detail"] == "INDEX_NOT_READY"
        assert len(recorder.sent_messages) == 2
        assert recorder.sent_messages[1]["Subject"].startswith("[CẢNH BÁO]")


def test_smtp_unconfigured_or_smtp_exception_is_graceful_noop_without_secret_leak(
    tmp_path, monkeypatch, caplog
):
    # 1. Unconfigured SMTP -> returns False quietly without touching SMTP
    unconfigured = make_smtp_settings(tmp_path, smtp_username="", smtp_password="")
    recorder = SMTPRecorder()
    monkeypatch.setattr(email_service, "get_settings", lambda: unconfigured)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)

    sent = email_service.send_admin_notification_email(
        ADMIN_EMAILS,
        "Kiểm thử cấu hình trống",
        "Nội dung thuần",
        "<p>Nội dung HTML</p>",
    )
    assert sent is False
    assert len(recorder.sent_messages) == 0

    # 2. SMTP raises SMTPAuthenticationError containing secret -> returns False, logs sanitized warning
    secret_pw = "ultra-secret-smtp-token-999"
    configured = make_smtp_settings(tmp_path, smtp_password=secret_pw)
    failing_smtp = SMTPRecorder(
        error=smtplib.SMTPAuthenticationError(
            535, f"Auth rejected for password {secret_pw}".encode("utf-8")
        )
    )
    monkeypatch.setattr(email_service, "get_settings", lambda: configured)
    monkeypatch.setattr(email_service.smtplib, "SMTP", failing_smtp)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: configured)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: FakeAdminPool(ADMIN_EMAILS))

    with caplog.at_level(logging.WARNING):
        ok = email_service.send_admin_notification_email(
            ADMIN_EMAILS,
            "Kiểm thử lỗi SMTP",
            "Nội dung thuần",
            "<p>Nội dung HTML</p>",
        )
    assert ok is False
    assert "admin_notification_email_failed" in caplog.text
    assert secret_pw not in caplog.text

    # 3. Crawl job completes cleanly even when SMTP fails
    q = Queue(tmp_path)
    j_id, _ = q.create_job("CRAWL", "operator")
    crawl_job(q, j_id, lambda limit: ([valid_fireant_article(6001)], []))
    assert q.get_job(j_id)["status"] == "COMPLETED"

    # 4. Backward compatibility of send_reset_email
    ok_smtp = SMTPRecorder()
    monkeypatch.setattr(email_service.smtplib, "SMTP", ok_smtp)
    email_service.send_reset_email(
        "user@finmind.vn", "http://localhost:5173/reset#token=abc", otp_code="123456"
    )
    assert len(ok_smtp.sent_messages) == 1
    assert "[123456]" in ok_smtp.sent_messages[0]["Subject"]


def test_manual_crawl_endpoint_and_zero_new_articles_and_ocr_hold_outcomes(
    tmp_path, monkeypatch
):
    from src.documents import admin_ingestion

    cfg = make_smtp_settings(tmp_path, writer_url=None)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(api, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    # 1. Manual POST /crawl with 0 new articles -> 1 clean completion email (not alert)
    monkeypatch.setattr(admin_ingestion, "collect_fireant", lambda *a, **kw: ([], []))
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.access] = lambda: Principal(
        UUID(int=7), frozenset({"ADMINISTRATOR"})
    )

    with TestClient(app) as client:
        r1 = client.post("/api/v1/admin/ingestion/crawl?limit=5")
        assert r1.status_code == 202
        assert len(recorder.sent_messages) == 1
        assert "[CẢNH BÁO]" not in recorder.sent_messages[0]["Subject"]
        plain1, _ = _message_bodies(recorder.sent_messages[0])
        assert "Không có bài viết mới cần lập chỉ mục" in plain1

        # 2. POST /pipeline when auto_index=True but writer_url=None -> 503 + alert email
        q = api.queue()
        q.config({**q.config(), "auto_index": True})
        r2 = client.post("/api/v1/admin/ingestion/pipeline")
        assert r2.status_code == 503
        assert len(recorder.sent_messages) == 2
        assert recorder.sent_messages[1]["Subject"].startswith("[CẢNH BÁO]")
        plain2, _ = _message_bodies(recorder.sent_messages[1])
        assert "ADMIN_INGEST_DATABASE_URL_REQUIRED" in plain2

    # 3. OCR-held article during crawl alerts admins that news could not reach corpus
    ocr_article = {
        **valid_fireant_article(7001),
        "content": "Xem tài liệu đính kèm như sau:",
        "raw": {
            "postID": 7001,
            "type": 1,
            "files": [
                {
                    "fileName": "nghi-quyet.pdf",
                    "fileContentUrl": "https://mobiv2.fireant.vn/News/NewsAttachedFile/7001",
                }
            ],
        },
    }
    q = Queue(tmp_path / "ocr-case")
    j_ocr, _ = q.create_job("CRAWL", "operator")

    def fake_extractor(queue_obj, job_ident, parent_aid, actor):
        rev = queue_obj.save_ocr_revision(
            job_ident,
            parent_aid,
            {
                **ocr_article,
                "extraction": {"parent_article_id": parent_aid, "requires_review": True, "files": []},
            },
            actor,
        )
        return rev, ["nghi-quyet.pdf"]

    crawl_job(q, j_ocr, lambda _limit: ([ocr_article], []), extractor=fake_extractor)
    assert len(recorder.sent_messages) == 3
    assert recorder.sent_messages[2]["Subject"].startswith("[CẢNH BÁO]")
    plain3, _ = _message_bodies(recorder.sent_messages[2])
    assert "OCR" in plain3


def test_scheduler_without_smtp_relays_immediately_to_local_backend_and_never_duplicates(
    tmp_path, monkeypatch
):
    import json as json_mod
    from src import main as backend_main

    scheduler_cfg = make_smtp_settings(tmp_path, smtp_username="", smtp_password="")
    backend_cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)
    monkeypatch.setattr(backend_main, "get_settings", lambda: backend_cfg)

    relay_app = FastAPI()
    relay_app.post("/api/v1/internal/job-notification-relay")(
        backend_main.internal_job_notification_relay
    )
    client = TestClient(relay_app)

    captured_tokens: list[tuple[str, str]] = []

    def fake_post_local_relay(url: str, payload_bytes: bytes, timeout: float = 15.0) -> int:
        data = json_mod.loads(payload_bytes.decode("utf-8"))
        captured_tokens.append((data["job_id"], data["token"]))
        # While backend handles the relay, backend has full SMTP settings
        monkeypatch.setattr(email_service, "get_settings", lambda: backend_cfg)
        monkeypatch.setattr(crawl_notifications, "get_settings", lambda: backend_cfg)
        try:
            resp = client.post("/api/v1/internal/job-notification-relay", json=data)
            return resp.status_code
        finally:
            monkeypatch.setattr(email_service, "get_settings", lambda: scheduler_cfg)
            monkeypatch.setattr(crawl_notifications, "get_settings", lambda: scheduler_cfg)

    monkeypatch.setattr(email_service, "get_settings", lambda: scheduler_cfg)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: scheduler_cfg)
    monkeypatch.setattr(crawl_notifications, "_post_local_relay", fake_post_local_relay)

    q = Queue(tmp_path)
    q.config({**q.config(), "auto_approve": True, "auto_index": True, "auto_activate": True})
    crawl_id, _ = q.create_job("CRAWL", "scheduler", daily_key="fireant:2026-12-06")

    def fake_index_fn(queue_obj, index_ident, _settings):
        queue_obj.update_job(
            index_ident,
            "ARCHIVED",
            phase="PUBLISHED_NEW_VERSION",
            corpus_version_id=CORPUS_ID,
            shared_chunk_count=154,
        )
        queue_obj.indexed(index_ident)

    run_full(
        q,
        crawl_id,
        scheduler_cfg,
        collector=lambda _limit: ([valid_fireant_article(8001)], []),
        index_fn=fake_index_fn,
    )

    # Sent IMMEDIATELY right when run_full finished via local backend relay!
    assert len(captured_tokens) == 1
    assert len(recorder.sent_messages) == 1
    msg = recorder.sent_messages[0]
    assert "[CẢNH BÁO]" not in msg["Subject"]
    plain, _ = _message_bodies(msg)
    assert "ĐÃ KÍCH HOẠT LÊN CORPUS" in plain

    # Security checks: proxied headers -> 404; wrong/replayed token -> 403; background flush -> 0 duplicates
    monkeypatch.setattr(email_service, "get_settings", lambda: backend_cfg)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: backend_cfg)
    job_id_sent, used_token = captured_tokens[0]
    assert (
        client.post(
            "/api/v1/internal/job-notification-relay",
            json={"job_id": job_id_sent, "token": used_token},
            headers={"X-Forwarded-For": "203.0.113.10"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/internal/job-notification-relay",
            json={"job_id": job_id_sent, "token": used_token},
        ).status_code
        == 403
    )
    assert (
        crawl_notifications.flush_pending_job_notifications(q, pool=pool, settings=backend_cfg)
        == 0
    )
    assert len(recorder.sent_messages) == 1


def test_standalone_index_success_and_missed_scheduler_flush_send_completion_emails(
    tmp_path, monkeypatch
):
    cfg = make_smtp_settings(tmp_path)
    pool = FakeAdminPool(ADMIN_EMAILS)
    recorder = SMTPRecorder()

    monkeypatch.setattr(api, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service, "get_settings", lambda: cfg)
    monkeypatch.setattr(email_service.smtplib, "SMTP", recorder)
    monkeypatch.setattr(crawl_notifications, "get_settings", lambda: cfg)
    monkeypatch.setattr(crawl_notifications, "get_pool", lambda: pool)

    q = Queue(tmp_path)
    c_id, _ = q.create_job("CRAWL", "admin")
    crawl_job(q, c_id, lambda _limit: ([valid_fireant_article(9001)], []), notify=False)
    # Mark manual crawl already notified so flush focuses on the un-notified scheduler job below
    crawl_notifications._write_job_notif_meta(
        q, c_id, {"status": "SENT", "sent_for_status": "COMPLETED"}
    )
    aid = q.articles()[0]["id"]
    q.review(aid, "APPROVED", "Đạt chuẩn nội dung.", "admin")

    def fake_ok_index_job(queue_obj, ident, _settings):
        queue_obj.update_job(
            ident,
            "ACTIVE",
            phase="PUBLISHED_NEW_VERSION",
            corpus_version_id=CORPUS_ID,
            shared_chunk_count=46955,
        )

    monkeypatch.setattr(api, "index_job", fake_ok_index_job)

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.access] = lambda: Principal(
        UUID(int=9), frozenset({"ADMINISTRATOR"})
    )

    with TestClient(app) as client:
        resp = client.post("/api/v1/admin/ingestion/index", json={"article_ids": [aid]})
        assert resp.status_code == 202

    assert len(recorder.sent_messages) == 1
    assert "Hoàn tất tạo chỉ mục & kích hoạt Corpus" in recorder.sent_messages[0]["Subject"]
    plain_idx, _ = _message_bodies(recorder.sent_messages[0])
    assert "46.955 chunk" in plain_idx

    # Simulate a pre-existing scheduler crawl finished earlier today before SMTP relay existed
    sched_id, _ = q.create_job("CRAWL", "scheduler", daily_key="fireant:2026-12-06")
    q.update_job(
        sched_id,
        "COMPLETED",
        phase="WAITING_REVIEW",
        fetched=20,
        new_articles=14,
        duplicates=6,
        auto_review={"approved": 14, "quarantined": 0},
        pipeline={"stage": "INDEX", "articles": 14, "auto_activate": True, "index_status": "ARCHIVED"},
    )
    flushed = crawl_notifications.flush_pending_job_notifications(q, pool=pool, settings=cfg)
    assert flushed == 1
    assert len(recorder.sent_messages) == 2
    assert "14 bài mới" in recorder.sent_messages[1]["Subject"]
    # Second flush is a strict no-op
    assert crawl_notifications.flush_pending_job_notifications(q, pool=pool, settings=cfg) == 0


