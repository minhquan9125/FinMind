"""Admin email notifications for news crawl jobs and corpus promotion outcomes.

Every finished crawl (manual, pipeline, or scheduled) and every blocked/failed
news-to-corpus operation sends a Vietnamese summary or ``[CẢNH BÁO]`` alert to
all active ``ADMINISTRATOR`` accounts, without ever raising into job workers.
"""
from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import html
import inspect
import json
import logging
import os
import secrets
from typing import Any
import urllib.error
import urllib.request

from ..auth.email_service import _secret_str_value, send_admin_notification_email
from ..core.config import get_settings
from ..core.db import get_pool
from .job_errors import redact

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

ADMIN_EMAILS_SQL = """
SELECT DISTINCT u.email
FROM public.users u
JOIN public.user_roles ur ON ur.user_id = u.user_id
JOIN public.roles r ON r.role_id = ur.role_id
WHERE u.is_active IS TRUE
  AND r.role_code = 'ADMINISTRATOR'
  AND u.email IS NOT NULL
ORDER BY u.email
""".strip()

_ADMIN_EMAILS_LEGACY_SQL = ADMIN_EMAILS_SQL.replace("r.role_code", "r.code")


_RESERVED_NON_ROUTABLE_TLDS = (".test", ".invalid", ".example", ".localhost", ".local")


def _is_valid_email(value: object) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.replace("\r", "").replace("\n", "").strip()
    if not cleaned or " " in cleaned or "@" not in cleaned:
        return False
    local, _, domain = cleaned.partition("@")
    domain_lower = domain.lower()
    if (
        not local
        or "." not in domain_lower
        or domain_lower.startswith(".")
        or domain_lower.endswith(".")
    ):
        return False
    if domain_lower in {"example.com", "example.org", "example.net"} or domain_lower.endswith(
        _RESERVED_NON_ROUTABLE_TLDS
    ):
        return False
    return True


def _extract_emails(rows: Iterable[Any] | None) -> list[str]:
    if not rows:
        return []
    emails: list[str] = []
    seen: set[str] = set()
    for row in rows:
        candidate: object = None
        if isinstance(row, str):
            candidate = row
        elif isinstance(row, Mapping):
            candidate = row.get("email")
        else:
            try:
                candidate = row["email"]
            except Exception:
                try:
                    candidate = row[0]
                except Exception:
                    candidate = None
        if isinstance(candidate, str):
            cleaned = candidate.strip()
            key = cleaned.lower()
            if _is_valid_email(cleaned) and key not in seen:
                seen.add(key)
                emails.append(cleaned)
    return emails


def _fallback_admin_emails(settings: Any) -> list[str]:
    fallback = str(getattr(settings, "smtp_username", "") or "").strip()
    if _is_valid_email(fallback):
        return [fallback]
    return []


async def _fetch_rows_from_async_conn(conn: Any) -> list[Any]:
    fetch_fn = getattr(conn, "fetch", None)
    if not callable(fetch_fn):
        return []
    try:
        result = fetch_fn(ADMIN_EMAILS_SQL)
        rows = await result if inspect.isawaitable(result) else result
        return list(rows or [])
    except Exception as exc:
        if "role_code" in str(exc):
            result = fetch_fn(_ADMIN_EMAILS_LEGACY_SQL)
            rows = await result if inspect.isawaitable(result) else result
            return list(rows or [])
        raise


async def _query_async_pool(target_pool: Any) -> list[str]:
    acquire = getattr(target_pool, "acquire", None)
    if callable(acquire):
        acquired = acquire()
        if hasattr(acquired, "__aenter__"):
            async with acquired as conn:
                return _extract_emails(await _fetch_rows_from_async_conn(conn))
        if inspect.isawaitable(acquired):
            conn = await acquired
            return _extract_emails(await _fetch_rows_from_async_conn(conn))
    return _extract_emails(await _fetch_rows_from_async_conn(target_pool))


def _query_sync_conn(conn: Any) -> list[str]:
    execute = getattr(conn, "execute", None)
    if callable(execute):
        try:
            cur = execute(ADMIN_EMAILS_SQL)
        except Exception as exc:
            if "role_code" in str(exc):
                cur = execute(_ADMIN_EMAILS_LEGACY_SQL)
            else:
                raise
        fetchall = getattr(cur, "fetchall", None)
        rows = fetchall() if callable(fetchall) else list(cur or [])
        return _extract_emails(rows)
    cursor_fn = getattr(conn, "cursor", None)
    if callable(cursor_fn):
        with cursor_fn() as cur:
            try:
                cur.execute(ADMIN_EMAILS_SQL)
            except Exception as exc:
                if "role_code" in str(exc):
                    cur.execute(_ADMIN_EMAILS_LEGACY_SQL)
                else:
                    raise
            return _extract_emails(cur.fetchall())
    return []


def _query_sync_pool(target_pool: Any) -> list[str]:
    connection_fn = getattr(target_pool, "connection", None)
    if callable(connection_fn):
        with connection_fn() as conn:
            return _query_sync_conn(conn)
    return _query_sync_conn(target_pool)


def _is_async_pool(target_pool: Any) -> bool:
    if inspect.iscoroutinefunction(getattr(target_pool, "fetch", None)):
        return True
    acquire = getattr(target_pool, "acquire", None)
    if callable(acquire):
        return True
    return False


async def get_admin_recipient_emails_async(
    pool: Any = None,
    *,
    settings: Any = None,
) -> list[str]:
    """Async lookup of active ADMINISTRATOR emails with SMTP sender fallback."""
    try:
        cfg = settings or get_settings()
    except Exception:
        cfg = None

    active_pool = pool
    if active_pool is None:
        try:
            active_pool = get_pool()
        except Exception:
            active_pool = None

    if active_pool is not None:
        try:
            if _is_async_pool(active_pool):
                emails = await _query_async_pool(active_pool)
            else:
                emails = await asyncio.to_thread(_query_sync_pool, active_pool)
            if emails:
                return emails
        except Exception as exc:
            logger.warning(
                "admin_recipient_lookup_failed mode=async error_type=%s",
                type(exc).__name__,
            )

    return _fallback_admin_emails(cfg) if cfg is not None else []


def get_admin_recipient_emails(
    pool: Any = None,
    *,
    settings: Any = None,
) -> list[str]:
    """Resolve active ADMINISTRATOR emails from PostgreSQL (sync or async pool).

    Falls back to ``[settings.smtp_username]`` (when it is a valid email) if the
    database pool is unavailable, mocked without query methods, or returns empty.
    """
    try:
        cfg = settings or get_settings()
    except Exception:
        cfg = None

    active_pool = pool
    if active_pool is None:
        try:
            active_pool = get_pool()
        except Exception:
            active_pool = None

    if active_pool is not None:
        try:
            if _is_async_pool(active_pool):
                pool_loop = getattr(active_pool, "_loop", None)
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None

                if (
                    pool_loop is not None
                    and getattr(pool_loop, "is_running", lambda: False)()
                    and pool_loop is not running_loop
                ):
                    emails = asyncio.run_coroutine_threadsafe(
                        _query_async_pool(active_pool),
                        pool_loop,
                    ).result(timeout=8)
                elif running_loop is None:
                    emails = asyncio.run(_query_async_pool(active_pool))
                else:
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        emails = executor.submit(
                            lambda: asyncio.run(_query_async_pool(active_pool))
                        ).result(timeout=8)
            else:
                emails = _query_sync_pool(active_pool)
            if emails:
                return emails
        except Exception as exc:
            logger.warning(
                "admin_recipient_lookup_failed mode=sync error_type=%s",
                type(exc).__name__,
            )
    elif (
        cfg is not None
        and getattr(cfg, "admin_state_backend", "sqlite") == "postgres"
        and not os.environ.get("PYTEST_CURRENT_TEST")
    ):
        try:
            from .admin_state import open_connection

            with open_connection() as conn:
                emails = _query_sync_conn(conn)
            if emails:
                return emails
        except Exception as exc:
            logger.warning(
                "admin_recipient_direct_pg_lookup_failed error_type=%s",
                type(exc).__name__,
            )
        for attr in ("database_url", "admin_ingest_database_url"):
            dsn = _secret_str_value(getattr(cfg, attr, None)).strip()
            if not dsn:
                continue
            try:
                import psycopg

                with psycopg.connect(dsn, connect_timeout=8) as conn:
                    emails = _query_sync_conn(conn)
                if emails:
                    return emails
            except Exception:
                continue

    return _fallback_admin_emails(cfg) if cfg is not None else []


def _format_vn_timestamp(raw_iso: str | None = None) -> str:
    dt: datetime | None = None
    if isinstance(raw_iso, str) and raw_iso.strip():
        try:
            parsed = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
            dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            dt = None
    if dt is None:
        dt = datetime.now(timezone.utc)
    return dt.astimezone(VN_TZ).strftime("%d/%m/%Y %H:%M:%S (GMT+7)")


def _format_actor(actor: object, daily_key: object = None) -> str:
    raw = str(actor or "system").strip()
    if raw == "scheduler" or (isinstance(daily_key, str) and daily_key.startswith("fireant:")):
        if isinstance(daily_key, str) and daily_key:
            return f"Tự động theo lịch ({raw} · {daily_key})"
        return "Tự động theo lịch (scheduler)"
    return f"Thủ công bởi quản trị viên ({raw})"


def _format_provider(raw_provider: object) -> str:
    text = str(raw_provider or "fireant").strip().lower()
    if text == "fireant":
        return "FireAnt"
    if text == "cafef":
        return "CafeF"
    if text == "fireant+cafef":
        return "FireAnt + CafeF (dự phòng)"
    if text == "cafef+fireant":
        return "CafeF + FireAnt (dự phòng)"
    return text.upper() if text else "FireAnt"


def _job_article_status_counts(queue: Any, job_id: str) -> dict[str, int]:
    try:
        with queue.connect() as conn:
            rows = conn.execute(
                "SELECT a.status, count(*) FROM job_articles ja "
                "JOIN articles a ON a.id = ja.article_id "
                "WHERE ja.job_id = ? GROUP BY a.status",
                (job_id,),
            ).fetchall()
        return {str(r[0]): int(r[1]) for r in rows}
    except Exception:
        return {}


def _skip_reason_vi(code: str) -> str:
    mapping = {
        "CRAWL_NOT_COMPLETED": "Tiến trình cào tin chưa hoàn tất hoặc gặp lỗi nên không thể chạy bước lập chỉ mục.",
        "AUTO_INDEX_OFF": "Chế độ tự động lập chỉ mục (auto_index) đang tắt.",
        "ADMIN_INGEST_DATABASE_URL_REQUIRED": "Thiếu cấu hình kết nối ghi CSDL (ADMIN_INGEST_DATABASE_URL) nên không thể ghi vector/chunk vào Corpus.",
        "NO_APPROVED_ARTICLES": "Không có bài viết nào đạt trạng thái APPROVED để đưa lên Corpus.",
        "ANOTHER_JOB_IS_RUNNING": "Đang có một tiến trình khác chạy trong hàng đợi nên bước cập nhật Corpus bị chặn.",
        "SHARED_BASE_CHANGED_REBUILD_REQUIRED": "Phiên bản Corpus nền đã thay đổi trong lúc xử lý; cần lập chỉ mục lại.",
        "INDEX_NOT_READY": "Chỉ mục chưa ở trạng thái sẵn sàng để kích hoạt Corpus.",
        "INDEX_STATE_CHANGED": "Trạng thái phiên bản chỉ mục trong CSDL đã thay đổi ngoài dự kiến.",
        "INDEX_CHANGED_SINCE_BUILD": "Manifest chỉ mục không khớp với bản đã xây dựng.",
        "INDEX_ACTIVATION_UNAVAILABLE": "Không thể kết nối hoặc kích hoạt phiên bản Corpus mới trên CSDL.",
    }
    return mapping.get(code, f"Bị chặn hoặc bỏ qua ({redact(code, 200)})")


def _extract_error_summary(details: Mapping[str, Any]) -> str | None:
    err_detail = details.get("error_detail")
    if isinstance(err_detail, Mapping):
        code = str(err_detail.get("code") or details.get("error") or "ERROR")
        phase = str(err_detail.get("phase") or details.get("phase") or "")
        msg = redact(err_detail.get("message") or code, 300)
        prefix = f"[{phase}] " if phase else ""
        return f"{prefix}{code}: {msg}" if msg and msg != code else f"{prefix}{code}"
    if details.get("error"):
        return redact(details.get("error"), 300)
    return None


def _render_html_card(
    *,
    is_alert: bool,
    headline: str,
    lead: str,
    rows: list[tuple[str, str]],
    reasons: list[str],
    footer_note: str,
) -> str:
    badge_bg = "#dc2626" if is_alert else "#126ee9"
    badge_label = "FM · CẢNH BÁO CORPUS / CÀO TIN" if is_alert else "FM · Báo cáo Cào tin & Corpus"
    banner_bg = "#fef2f2" if is_alert else "#ecfdf5"
    banner_border = "#fca5a5" if is_alert else "#6ee7b7"
    banner_color = "#991b1b" if is_alert else "#065f46"

    table_rows_html = "".join(
        f"""
        <tr>
          <td style="padding:8px 10px;border-bottom:1px solid #edf1f7;font-size:13px;color:#64748b;width:42%;vertical-align:top;">
            {html.escape(label)}
          </td>
          <td style="padding:8px 10px;border-bottom:1px solid #edf1f7;font-size:13px;font-weight:600;color:#0e1623;vertical-align:top;">
            {html.escape(value)}
          </td>
        </tr>
        """
        for label, value in rows
    )

    reasons_block = ""
    if reasons:
        items_html = "".join(
            f'<li style="margin:4px 0;">{html.escape(item)}</li>' for item in reasons
        )
        reasons_title = "Nguyên nhân / Chi tiết cần kiểm tra:" if is_alert else "Ghi chú chi tiết:"
        reasons_block = f"""
        <div style="margin:18px 0;padding:14px 16px;border-radius:12px;background:{banner_bg};border:1px solid {banner_border};color:{banner_color};font-size:13px;line-height:1.6;">
          <div style="font-weight:700;margin-bottom:6px;">{html.escape(reasons_title)}</div>
          <ul style="margin:0;padding-left:18px;">{items_html}</ul>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="vi">
<body style="margin:0;padding:24px 12px;background:#f4f7fb;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#17263e;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e9f3;border-radius:16px;padding:28px 26px;">
    <div style="margin-bottom:16px;">
      <span style="display:inline-block;padding:6px 11px;border-radius:8px;background:{badge_bg};color:#ffffff;font-weight:700;font-size:12px;letter-spacing:0.02em;">
        {html.escape(badge_label)}
      </span>
    </div>
    <h2 style="margin:0 0 10px;font-size:20px;line-height:1.35;color:#0e1623;">
      {html.escape(headline)}
    </h2>
    <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#334155;">
      {html.escape(lead)}
    </p>
    <table style="width:100%;border-collapse:collapse;margin:12px 0;border-top:1px solid #edf1f7;">
      {table_rows_html}
    </table>
    {reasons_block}
    <p style="margin:18px 0 0;padding-top:14px;border-top:1px solid #edf1f7;font-size:12px;line-height:1.6;color:#64748b;">
      {html.escape(footer_note)}
    </p>
  </div>
</body>
</html>
"""


def build_index_failure_email(
    queue: Any | None,
    job_id: str | None = None,
    *,
    actor: str | None = None,
    reason_code: str | None = None,
    error_detail: str | None = None,
    article_count: int | None = None,
    phase: str | None = None,
) -> tuple[str, str, str]:
    """Build (subject, plain_body, html_body) for a standalone corpus index/activate failure."""
    job: Mapping[str, Any] = {}
    details: Mapping[str, Any] = {}
    if queue is not None and job_id:
        try:
            job = queue.get_job(str(job_id))
            details = job.get("details") or {}
        except Exception:
            job = {}
            details = {}

    resolved_actor = actor or job.get("actor") or "admin"
    resolved_phase = phase or details.get("phase") or "INDEXING"
    resolved_count = (
        article_count
        if article_count is not None
        else len(details.get("article_ids") or [])
    )
    timestamp_str = _format_vn_timestamp(job.get("updated_at") or job.get("created_at"))
    err_summary = (
        redact(error_detail, 300)
        if error_detail
        else _extract_error_summary(details)
    )
    code = redact(reason_code or details.get("error") or "CORPUS_UPDATE_FAILED", 120)

    subject = "[CẢNH BÁO] FinMind · Không thể đưa tin tức mới lên Corpus"
    headline = "Cảnh báo: Đưa tin tức mới lên Corpus thất bại"
    lead = (
        "Hệ thống FinMind gặp sự cố khi lập chỉ mục hoặc kích hoạt phiên bản Corpus mới. "
        "Các bài viết đã duyệt hiện CHƯA được cập nhật lên Corpus phục vụ Chat."
    )

    rows = [
        ("Thời gian (VN)", timestamp_str),
        ("Người thực hiện / Nguồn kích hoạt", _format_actor(resolved_actor)),
        ("Giai đoạn gặp sự cố", str(resolved_phase)),
        ("Số bài viết liên quan", str(resolved_count)),
        ("Mã lỗi", code),
        ("Trạng thái Corpus", "CHƯA CẬP NHẬT — Giữ nguyên Corpus đang phục vụ trước đó"),
    ]

    reasons = [_skip_reason_vi(code)]
    if err_summary and err_summary != code:
        reasons.append(f"Chi tiết kỹ thuật: {err_summary}")

    plain_lines = [
        headline,
        "=" * len(headline),
        "",
        lead,
        "",
        *(f"- {label}: {val}" for label, val in rows),
        "",
        "Nguyên nhân / Chi tiết cần kiểm tra:",
        *(f"  * {r}" for r in reasons),
        "",
        "Vui lòng đăng nhập trang Quản trị FinMind (Admin Ingestion) để kiểm tra kết nối CSDL và chạy lại tiến trình.",
    ]
    plain_body = "\n".join(plain_lines)
    html_body = _render_html_card(
        is_alert=True,
        headline=headline,
        lead=lead,
        rows=rows,
        reasons=reasons,
        footer_note="Email tự động từ hệ thống quản trị dữ liệu FinMind. Vui lòng kiểm tra mục Quản trị nguồn tin & Corpus.",
    )
    return subject, plain_body, html_body


def build_crawl_outcome_email(
    queue: Any,
    crawl_job_id: str,
) -> tuple[bool, str, str, str]:
    """Inspect a finished CRAWL (and optional follow-up pipeline) and build email content.

    Returns ``(is_alert, subject, plain_body, html_body)``.
    """
    job = queue.get_job(str(crawl_job_id))
    if job.get("kind") == "INDEX":
        subject, plain_body, html_body = build_index_failure_email(queue, str(crawl_job_id))
        return True, subject, plain_body, html_body

    cfg = queue.config()
    details: dict[str, Any] = dict(job.get("details") or {})
    crawl_status = str(job.get("status") or "UNKNOWN")
    scope = details.get("scope") or details.get("crawl_scope") or {}
    failover = details.get("failover") if isinstance(details.get("failover"), Mapping) else {}
    primary_provider_name = _format_provider(scope.get("provider") or cfg.get("provider") or "fireant")
    if failover.get("triggered"):
        fb_name = _format_provider(failover.get("fallback_provider") or "cafef")
        provider = (
            f"{primary_provider_name} → {fb_name} (tự động chuyển dự phòng)"
            if failover.get("succeeded")
            else f"{primary_provider_name} (dự phòng {fb_name} cũng lỗi)"
        )
    else:
        provider = primary_provider_name
    symbols = scope.get("symbols") if "symbols" in scope else cfg.get("symbols") or []
    include_market = scope.get("include_market", cfg.get("include_market", True))
    scope_desc = (
        (", ".join(symbols[:15]) + (f" (+{len(symbols) - 15} mã)" if len(symbols) > 15 else ""))
        if symbols
        else "Không chọn mã riêng"
    )
    if include_market:
        scope_desc = f"{scope_desc} · Kèm tin thị trường chung"

    fetched = int(details.get("fetched", 0) or 0)
    new_articles = int(details.get("new_articles", 0) or 0)
    duplicates = int(details.get("duplicates", max(0, fetched - new_articles)) or 0)
    extracted = int(details.get("extracted", 0) or 0)
    crawl_errors: list[Any] = list(details.get("errors") or [])

    auto_review = details.get("auto_review")
    auto_review_ran = isinstance(auto_review, Mapping)
    approved_count = int(auto_review.get("approved", 0) or 0) if auto_review_ran else 0
    quarantined_count = int(auto_review.get("quarantined", 0) or 0) if auto_review_ran else 0

    article_states = _job_article_status_counts(queue, str(crawl_job_id))
    if not auto_review_ran:
        quarantined_count = max(quarantined_count, article_states.get("QUARANTINED", 0))

    pipeline = details.get("pipeline") if isinstance(details.get("pipeline"), Mapping) else None
    index_job_record: Mapping[str, Any] | None = None
    index_details: Mapping[str, Any] = {}
    if pipeline and pipeline.get("index_job_id"):
        try:
            index_job_record = queue.get_job(str(pipeline["index_job_id"]))
            index_details = index_job_record.get("details") or {}
        except Exception:
            index_job_record = None
            index_details = {}

    is_alert = False
    reasons: list[str] = []
    corpus_status_text = "Chưa cập nhật Corpus"

    # 1. Evaluate crawl stage health
    if failover.get("triggered") and failover.get("succeeded"):
        reasons.append(
            f"Nguồn chính ({primary_provider_name}) gặp sự cố ({int(failover.get('primary_error_count', 0) or 0)} lỗi), "
            f"hệ thống đã tự động chuyển sang nguồn dự phòng ({_format_provider(failover.get('fallback_provider') or 'cafef')}) "
            f"và thu thập được {int(failover.get('fallback_fetched', 0) or 0)} bài viết."
        )
    if crawl_status == "FAILED":
        is_alert = True
        err_summary = _extract_error_summary(details) or "Lỗi không xác định khi cào tin"
        reasons.append(f"Tiến trình cào tin thất bại (FAILED): {err_summary}")
        corpus_status_text = "THẤT BẠI — Không thể thu thập tin mới để đưa lên Corpus"
    elif crawl_status == "INTERRUPTED":
        is_alert = True
        reasons.append("Tiến trình cào tin đã bị dừng giữa chừng (INTERRUPTED).")
        corpus_status_text = "ĐÃ DỪNG — Tin tức mới chưa được đưa lên Corpus"
    elif crawl_status == "PARTIAL" or crawl_errors:
        is_alert = True
        sample_codes = []
        for item in crawl_errors[:3]:
            if isinstance(item, Mapping):
                phase_lbl = item.get("phase") or "COLLECTING"
                code_lbl = item.get("code") or "ERROR"
                sample_codes.append(f"{phase_lbl}:{code_lbl}")
        joined = ", ".join(sample_codes) if sample_codes else "Lỗi nguồn thu thập"
        reasons.append(
            f"Gặp {len(crawl_errors)} lỗi khi tải bài viết / trích xuất nguồn từ {provider} ({joined})."
        )

    # 2. Evaluate auto-review / article quality blocking when new articles arrived
    if crawl_status in ("COMPLETED", "PARTIAL") and new_articles > 0:
        if auto_review_ran and approved_count == 0:
            is_alert = True
            reasons.append(
                f"Thu thập được {new_articles} bài viết mới nhưng có 0 bài vượt qua kiểm duyệt tự động "
                f"(tạm giữ/quarantined: {quarantined_count}, chờ kiểm tra OCR/PDF: {extracted})."
            )
        elif not auto_review_ran:
            usable_pending = article_states.get("PENDING", 0) + article_states.get("APPROVED", 0) + article_states.get("INDEXED", 0)
            if usable_pending == 0 or (extracted >= new_articles and new_articles > 0):
                is_alert = True
                reasons.append(
                    f"Thu thập được {new_articles} bài viết mới nhưng toàn bộ đều bị tạm giữ hoặc cần kiểm tra OCR/tệp đính kèm "
                    f"(tạm giữ: {quarantined_count}, OCR/PDF: {extracted}), chưa thể đưa lên Corpus."
                )

    # 3. Evaluate follow-up corpus indexing & activation stage
    if crawl_status in ("COMPLETED", "PARTIAL"):
        if pipeline is not None:
            skipped = pipeline.get("skipped")
            pipe_error = _extract_error_summary(pipeline)
            if pipe_error:
                is_alert = True
                reasons.append(f"Bước tự động cập nhật Corpus gặp lỗi: {pipe_error}")
            if pipeline.get("stage") == "INDEX":
                idx_status = str(pipeline.get("index_status") or (index_job_record or {}).get("status") or "UNKNOWN")
                auto_activate = bool(pipeline.get("auto_activate"))
                indexed_articles = int(pipeline.get("articles", 0) or 0)
                idx_err = _extract_error_summary(index_details)

                if auto_activate and idx_status in ("ACTIVE", "ARCHIVED"):
                    corpus_status_text = (
                        f"ĐÃ KÍCH HOẠT LÊN CORPUS — {indexed_articles} bài viết đã được lập chỉ mục và phục vụ Chat"
                    )
                elif not auto_activate and idx_status in ("INDEXED", "ACTIVE", "ARCHIVED"):
                    corpus_status_text = (
                        f"ĐÃ LẬP CHỈ MỤC CSDL ({idx_status}) — {indexed_articles} bài viết sẵn sàng, chờ kích hoạt Corpus"
                    )
                else:
                    is_alert = True
                    corpus_status_text = (
                        f"LỖI CẬP NHẬT CORPUS — Tiến trình INDEX kết thúc với trạng thái {idx_status}"
                    )
                    detail_msg = f" ({idx_err})" if idx_err else ""
                    reasons.append(
                        f"Không thể đưa {indexed_articles} bài viết đã duyệt lên Corpus: trạng thái INDEX={idx_status}{detail_msg}."
                    )
            elif skipped:
                skip_code = str(skipped)
                if skip_code == "NO_APPROVED_ARTICLES":
                    if new_articles == 0 and quarantined_count == 0 and extracted == 0 and not crawl_errors:
                        corpus_status_text = "Không có bài viết mới cần lập chỉ mục — giữ nguyên Corpus hiện tại"
                    else:
                        is_alert = True
                        corpus_status_text = "CHƯA ĐƯA LÊN CORPUS — Không có bài viết đạt chuẩn APPROVED để lập chỉ mục"
                        reasons.append(_skip_reason_vi(skip_code))
                elif skip_code == "AUTO_INDEX_OFF":
                    if new_articles == 0 and not crawl_errors:
                        corpus_status_text = "Không có bài viết mới cần lập chỉ mục — giữ nguyên Corpus hiện tại"
                    elif is_alert:
                        corpus_status_text = "CHƯA ĐƯA LÊN CORPUS — Bài viết mới bị giữ kiểm tra chất lượng / OCR"
                    else:
                        corpus_status_text = (
                            "Cào tin hoàn tất — Tự động lập chỉ mục đang tắt (chờ duyệt / đưa lên Corpus thủ công)"
                        )
                else:
                    is_alert = True
                    corpus_status_text = f"BỊ CHẶN CẬP NHẬT CORPUS ({skip_code})"
                    reasons.append(_skip_reason_vi(skip_code))
        else:
            # Standalone manual crawl (without follow_up pipeline)
            if new_articles == 0 and not crawl_errors:
                corpus_status_text = "Không có bài viết mới cần lập chỉ mục — giữ nguyên Corpus hiện tại"
            elif is_alert:
                corpus_status_text = "CHƯA ĐƯA LÊN CORPUS — Cần kiểm tra lỗi nguồn hoặc bài viết bị tạm giữ/OCR"
            elif auto_review_ran and approved_count > 0:
                corpus_status_text = (
                    f"Đã duyệt tự động {approved_count} bài mới — sẵn sàng lập chỉ mục lên Corpus"
                )
            else:
                corpus_status_text = (
                    f"Đã lưu {new_articles} bài mới vào hàng đợi — đang chờ duyệt để đưa lên Corpus"
                )

    timestamp_str = _format_vn_timestamp(job.get("updated_at") or job.get("created_at"))
    actor_str = _format_actor(job.get("actor"), job.get("daily_key"))

    if auto_review_ran:
        review_summary = f"Đã duyệt: {approved_count} · Tạm giữ (Quarantined): {quarantined_count}"
    else:
        review_summary = f"Tắt tự động duyệt · Tạm giữ ban đầu: {quarantined_count}"
    if extracted:
        review_summary += f" · Trích xuất OCR/PDF (chờ duyệt): {extracted}"

    if is_alert:
        subject = f"[CẢNH BÁO] FinMind · Sự cố cào tin / cập nhật Corpus ({provider})"
        headline = "Cảnh báo cào tin tức hoặc cập nhật Corpus không thành công"
        lead = (
            f"Hệ thống ghi nhận sự cố trong phiên cào tin {provider} hoặc không thể đưa tin tức mới lên Corpus. "
            "Vui lòng xem chi tiết bên dưới để xử lý kịp thời."
        )
    else:
        subject = f"[FinMind] Hoàn tất cào tin {provider} ({new_articles} bài mới)"
        headline = f"Báo cáo hoàn tất cào tin tức {provider}"
        lead = (
            f"Phiên cào tin tức từ nguồn {provider} đã hoàn tất ổn định. "
            "Dưới đây là kết quả thu thập và trạng thái cập nhật Corpus."
        )

    rows = [
        ("Thời gian hoàn tất (VN)", timestamp_str),
        ("Nguồn kích hoạt", actor_str),
        ("Nhà cung cấp nguồn", provider),
        ("Phạm vi thu thập", scope_desc),
        ("Trạng thái tiến trình", crawl_status),
        ("Bài viết thu thập / Mới / Trùng", f"{fetched} thu thập · {new_articles} bài mới · {duplicates} trùng lặp"),
        ("Kết quả kiểm duyệt chất lượng", review_summary),
        ("Trạng thái Corpus", corpus_status_text),
    ]

    plain_lines = [
        headline,
        "=" * len(headline),
        "",
        lead,
        "",
        *(f"- {label}: {val}" for label, val in rows),
    ]
    if reasons:
        plain_lines.extend(
            [
                "",
                "Nguyên nhân / Chi tiết:",
                *(f"  * {r}" for r in reasons),
            ]
        )
    plain_lines.extend(
        [
            "",
            "Hệ thống Quản trị Dữ liệu & Corpus · FinMind",
        ]
    )
    plain_body = "\n".join(plain_lines)
    html_body = _render_html_card(
        is_alert=is_alert,
        headline=headline,
        lead=lead,
        rows=rows,
        reasons=reasons,
        footer_note="Email tự động từ hệ thống quản trị dữ liệu FinMind sau mỗi phiên cào tin / cập nhật Corpus.",
    )
    return is_alert, subject, plain_body, html_body


def build_index_success_email(
    queue: Any,
    job_id: str,
) -> tuple[str, str, str]:
    """Build (subject, plain_body, html_body) when a standalone INDEX/ACTIVATE job completes."""
    job = queue.get_job(str(job_id))
    details: Mapping[str, Any] = dict(job.get("details") or {})
    status = str(job.get("status") or "ACTIVE")
    resolved_actor = job.get("activated_by") or job.get("actor") or "admin"
    article_count = len(details.get("article_ids") or [])
    chunk_count = details.get("shared_chunk_count")
    timestamp_str = _format_vn_timestamp(job.get("updated_at") or job.get("created_at"))

    if status in ("ACTIVE", "ARCHIVED"):
        subject = f"[FinMind] Hoàn tất tạo chỉ mục & kích hoạt Corpus ({article_count} bài viết)"
        headline = "Hoàn tất tạo chỉ mục và kích hoạt phiên bản Corpus mới"
        lead = (
            "Tiến trình lập chỉ mục vector/chunk và chuyển phiên bản Corpus phục vụ Chat "
            "đã hoàn tất thành công."
        )
        corpus_state = f"ĐÃ KÍCH HOẠT LÊN CORPUS — {article_count} bài viết đã sẵn sàng phục vụ Chat"
    else:
        subject = f"[FinMind] Hoàn tất tạo chỉ mục CSDL ({article_count} bài viết · chờ kích hoạt)"
        headline = "Hoàn tất tạo chỉ mục CSDL (chờ kích hoạt Corpus)"
        lead = (
            "Các bài viết đã duyệt đã được cắt chunk và tạo vector trong CSDL, "
            "sẵn sàng để quản trị viên bấm kích hoạt Corpus."
        )
        corpus_state = f"ĐÃ LẬP CHỈ MỤC ({status}) — Chờ kích hoạt Corpus"

    rows = [
        ("Thời gian hoàn tất (VN)", timestamp_str),
        ("Người thực hiện / Nguồn kích hoạt", _format_actor(resolved_actor)),
        ("Trạng thái tiến trình", status),
        ("Số bài viết đã lập chỉ mục", str(article_count)),
    ]
    if chunk_count is not None:
        rows.append(("Tổng dữ liệu tìm kiếm chung", f"{int(chunk_count):,} chunk".replace(",", ".")))
    rows.append(("Trạng thái Corpus", corpus_state))

    plain_lines = [
        headline,
        "=" * len(headline),
        "",
        lead,
        "",
        *(f"- {label}: {val}" for label, val in rows),
        "",
        "Hệ thống Quản trị Dữ liệu & Corpus · FinMind",
    ]
    plain_body = "\n".join(plain_lines)
    html_body = _render_html_card(
        is_alert=False,
        headline=headline,
        lead=lead,
        rows=rows,
        reasons=[],
        footer_note="Email tự động từ hệ thống quản trị dữ liệu FinMind ngay khi tiến trình hoàn tất.",
    )
    return subject, plain_body, html_body


def _smtp_is_configured(settings: Any = None) -> bool:
    try:
        cfg = settings or get_settings()
    except Exception:
        return False
    host = str(getattr(cfg, "smtp_host", "") or "").strip()
    user = str(getattr(cfg, "smtp_username", "") or "").strip()
    pw = _secret_str_value(getattr(cfg, "smtp_password", None)).strip()
    return bool(host and user and pw)


def _canonical_notif_status(status: str) -> str:
    return "ACTIVE" if status == "ARCHIVED" else status


def _read_job_notif_meta(queue: Any | None, job_id: str | None) -> tuple[str | None, dict[str, Any]]:
    if queue is None or not job_id:
        return None, {}
    try:
        job = queue.get_job(str(job_id))
        status = _canonical_notif_status(str(job.get("status") or ""))
        meta = (job.get("details") or {}).get("email_notification")
        return status, dict(meta) if isinstance(meta, Mapping) else {}
    except Exception:
        return None, {}


def _write_job_notif_meta(queue: Any | None, job_id: str | None, meta: dict[str, Any]) -> None:
    if queue is None or not job_id:
        return
    try:
        from .admin_ingestion import canonical

        with queue.connect() as conn:
            row = conn.execute("SELECT details FROM jobs WHERE id=?", (str(job_id),)).fetchone()
            if not row:
                return
            data = json.loads(row[0])
            data["email_notification"] = meta
            conn.execute("UPDATE jobs SET details=? WHERE id=?", (canonical(data), str(job_id)))
    except Exception:
        pass


def _already_notified_for_current_status(queue: Any | None, job_id: str | None) -> bool:
    cur_status, meta = _read_job_notif_meta(queue, job_id)
    if not cur_status or meta.get("status") != "SENT":
        return False
    sent_for = _canonical_notif_status(str(meta.get("sent_for_status") or ""))
    return bool(sent_for and sent_for == cur_status)


def _post_local_relay(url: str, payload_bytes: bytes, timeout: float = 15.0) -> int:
    req = urllib.request.Request(
        url,
        data=payload_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(getattr(resp, "status", 200))


def _relay_via_local_backend(queue: Any | None, job_id: str | None) -> bool:
    """Trigger immediate email dispatch on the local backend container when worker lacks SMTP env."""
    if queue is None or not job_id:
        return False
    if os.environ.get("PYTEST_CURRENT_TEST") and _post_local_relay is _DEFAULT_POST_LOCAL_RELAY:
        return False
    try:
        cur_status, _ = _read_job_notif_meta(queue, job_id)
        if not cur_status:
            return False
        token = secrets.token_hex(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now_iso = datetime.now(timezone.utc).isoformat()
        _write_job_notif_meta(
            queue,
            job_id,
            {
                "status": "PENDING_RELAY",
                "target_status": cur_status,
                "token_sha256": token_hash,
                "requested_at": now_iso,
            },
        )
        port = str(os.environ.get("FINMIND_API_PORT") or "18000").strip()
        relay_url = str(
            os.environ.get("FINMIND_INTERNAL_NOTIFY_URL")
            or f"http://127.0.0.1:{port}/api/v1/internal/job-notification-relay"
        ).strip()
        body = json.dumps({"job_id": str(job_id), "token": token}).encode("utf-8")
        status_code = _post_local_relay(relay_url, body, timeout=15.0)
        return 200 <= status_code < 300
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning(
            "local_backend_notification_relay_deferred job_id=%s error_type=%s",
            job_id,
            type(exc).__name__,
        )
        return False
    except Exception as exc:
        logger.warning(
            "local_backend_notification_relay_error job_id=%s error_type=%s",
            job_id,
            type(exc).__name__,
        )
        return False


_DEFAULT_POST_LOCAL_RELAY = _post_local_relay


def _dispatch_job_notification_direct(
    queue: Any,
    job_id: str,
    *,
    pool: Any = None,
    settings: Any = None,
) -> bool:
    """Send notification for a finished CRAWL or standalone INDEX job using configured SMTP."""
    job = queue.get_job(str(job_id))
    kind = str(job.get("kind") or "")
    status = str(job.get("status") or "")
    canon_status = _canonical_notif_status(status)

    recipients = get_admin_recipient_emails(pool=pool, settings=settings)
    if not recipients:
        return False

    if kind == "INDEX":
        if status in ("ACTIVE", "INDEXED", "ARCHIVED"):
            subject, plain_body, html_body = build_index_success_email(queue, str(job_id))
        else:
            subject, plain_body, html_body = build_index_failure_email(queue, str(job_id))
    else:
        _, subject, plain_body, html_body = build_crawl_outcome_email(queue, str(job_id))

    sent = send_admin_notification_email(recipients, subject, plain_body, html_body)
    if sent:
        _write_job_notif_meta(
            queue,
            str(job_id),
            {
                "status": "SENT",
                "sent_for_status": canon_status,
                "sent_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    return sent


def consume_and_send_relayed_notification(
    queue: Any,
    job_id: str,
    token: str,
    *,
    pool: Any = None,
    settings: Any = None,
) -> bool:
    """Validate one-time relay token in shared queue DB and immediately send admin Gmail."""
    if not token or not isinstance(token, str):
        return False
    try:
        from .admin_ingestion import canonical

        provided_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        claimed = False
        with queue.connect() as conn:
            row = conn.execute("SELECT status,details FROM jobs WHERE id=?", (str(job_id),)).fetchone()
            if not row:
                return False
            cur_status = _canonical_notif_status(str(row[0] or ""))
            details = json.loads(row[1])
            meta = details.get("email_notification")
            if not isinstance(meta, Mapping):
                return False
            if meta.get("status") == "SENT" and _canonical_notif_status(str(meta.get("sent_for_status") or "")) == cur_status:
                return False
            expected_hash = str(meta.get("token_sha256") or "")
            if not expected_hash or not hmac.compare_digest(provided_hash, expected_hash):
                return False
            details["email_notification"] = {
                "status": "SENDING",
                "target_status": cur_status,
                "claimed_at": datetime.now(timezone.utc).isoformat(),
            }
            conn.execute("UPDATE jobs SET details=? WHERE id=?", (canonical(details), str(job_id)))
            claimed = True

        if not claimed:
            return False
        sent = _dispatch_job_notification_direct(queue, str(job_id), pool=pool, settings=settings)
        if not sent:
            _write_job_notif_meta(
                queue,
                str(job_id),
                {
                    "status": "PENDING_RELAY",
                    "target_status": cur_status,
                    "requested_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return sent
    except Exception as exc:
        logger.warning(
            "consume_relayed_notification_failed job_id=%s error_type=%s",
            job_id,
            type(exc).__name__,
        )
        return False


def flush_pending_job_notifications(
    queue: Any,
    *,
    pool: Any = None,
    settings: Any = None,
    lookback_hours: float = 18.0,
) -> int:
    """Send any pending/missed scheduler notifications once when backend has SMTP configured."""
    try:
        cfg = settings or get_settings()
    except Exception:
        return 0
    if not _smtp_is_configured(cfg):
        return 0

    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=lookback_hours)
    relay_grace = now_utc - timedelta(seconds=10)
    sent_count = 0

    try:
        recent_jobs = queue.jobs()
    except Exception:
        return 0

    for job in recent_jobs:
        try:
            jid = str(job.get("id") or "")
            kind = str(job.get("kind") or "")
            status = str(job.get("status") or "")
            actor = str(job.get("actor") or "")
            details = job.get("details") or {}
            if not jid or status in ("QUEUED", "RUNNING"):
                continue
            if kind not in ("CRAWL", "INDEX"):
                continue
            # Scheduler INDEX jobs are already reported inside the parent CRAWL AUTO_PIPELINE email
            if kind == "INDEX" and actor == "scheduler":
                continue
            # Scheduler CRAWL jobs in COMPLETED/PARTIAL wait until follow_up writes 'pipeline'
            if kind == "CRAWL" and actor == "scheduler" and status in ("COMPLETED", "PARTIAL") and "pipeline" not in details:
                continue

            updated_raw = str(job.get("updated_at") or job.get("created_at") or "")
            if updated_raw:
                parsed = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
                dt_utc = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
                if dt_utc < cutoff:
                    continue

            canon_status = _canonical_notif_status(status)
            meta = details.get("email_notification") if isinstance(details.get("email_notification"), Mapping) else {}
            m_status = str(meta.get("status") or "")
            if m_status == "SENT" and _canonical_notif_status(str(meta.get("sent_for_status") or "")) == canon_status:
                continue
            if m_status == "SENDING":
                claimed_raw = str(meta.get("claimed_at") or "")
                if claimed_raw:
                    c_dt = datetime.fromisoformat(claimed_raw.replace("Z", "+00:00"))
                    if (c_dt if c_dt.tzinfo else c_dt.replace(tzinfo=timezone.utc)) > now_utc - timedelta(seconds=60):
                        continue
            if m_status == "PENDING_RELAY" and meta.get("token_sha256"):
                req_raw = str(meta.get("requested_at") or "")
                if req_raw:
                    r_dt = datetime.fromisoformat(req_raw.replace("Z", "+00:00"))
                    if (r_dt if r_dt.tzinfo else r_dt.replace(tzinfo=timezone.utc)) > relay_grace:
                        continue

            if _dispatch_job_notification_direct(queue, jid, pool=pool, settings=cfg):
                sent_count += 1
        except Exception:
            continue

    return sent_count


def notify_admins_index_outcome(
    queue: Any,
    job_id: str,
    *,
    pool: Any = None,
    settings: Any = None,
) -> bool:
    """Notify all ADMINISTRATOR users immediately when a standalone INDEX/ACTIVATE job finishes."""
    try:
        if _already_notified_for_current_status(queue, job_id):
            return False
        cfg = settings or get_settings()
        if not _smtp_is_configured(cfg):
            return _relay_via_local_backend(queue, job_id)
        return _dispatch_job_notification_direct(queue, str(job_id), pool=pool, settings=cfg)
    except Exception as exc:
        logger.warning(
            "notify_admins_index_outcome_suppressed job_id=%s error_type=%s",
            job_id,
            type(exc).__name__,
        )
        return False


def notify_admins_index_failure(
    queue: Any | None,
    job_id: str | None = None,
    *,
    actor: str | None = None,
    reason_code: str | None = None,
    error_detail: str | None = None,
    article_count: int | None = None,
    phase: str | None = None,
    pool: Any = None,
    settings: Any = None,
) -> bool:
    """Safely send an alert email to all ADMINISTRATOR users when corpus indexing/activation fails."""
    try:
        cfg = settings or get_settings()
        if not _smtp_is_configured(cfg) and queue is not None and job_id and reason_code is None:
            return _relay_via_local_backend(queue, job_id)
        recipients = get_admin_recipient_emails(pool=pool, settings=cfg)
        if not recipients:
            return False
        subject, plain_body, html_body = build_index_failure_email(
            queue,
            job_id,
            actor=actor,
            reason_code=reason_code,
            error_detail=error_detail,
            article_count=article_count,
            phase=phase,
        )
        sent = send_admin_notification_email(recipients, subject, plain_body, html_body)
        if sent and queue is not None and job_id and reason_code is None:
            cur_status, _ = _read_job_notif_meta(queue, job_id)
            if cur_status:
                _write_job_notif_meta(
                    queue,
                    job_id,
                    {
                        "status": "SENT",
                        "sent_for_status": cur_status,
                        "sent_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
        return sent
    except Exception as exc:
        logger.warning(
            "notify_admins_index_failure_suppressed error_type=%s",
            type(exc).__name__,
        )
        return False


def notify_admins_crawl_outcome(
    queue: Any,
    job_id: str,
    *,
    pool: Any = None,
    settings: Any = None,
) -> bool:
    """Safely inspect crawl (+ optional follow-up corpus pipeline) outcome and email all admins.

    If the current worker process lacks SMTP credentials (e.g., ``finmind-news-scheduler``),
    immediately relays the finished job notification to the local backend container over loopback.
    Never raises so crawl/index jobs and unit tests are never disrupted by notification errors.
    """
    try:
        if _already_notified_for_current_status(queue, job_id):
            return False
        cfg = settings or get_settings()
        if not _smtp_is_configured(cfg):
            return _relay_via_local_backend(queue, job_id)
        return _dispatch_job_notification_direct(queue, str(job_id), pool=pool, settings=cfg)
    except Exception as exc:
        logger.warning(
            "notify_admins_crawl_outcome_suppressed job_id=%s error_type=%s",
            job_id,
            type(exc).__name__,
        )
        return False
