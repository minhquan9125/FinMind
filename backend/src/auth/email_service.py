import html
import logging
import os
import smtplib
from email.message import EmailMessage

from ..core.config import get_settings

logger = logging.getLogger(__name__)

_STDLIB_SMTP = smtplib.SMTP
_STDLIB_SMTP_INIT = smtplib.SMTP.__init__
_STDLIB_SMTP_SEND = smtplib.SMTP.send_message


def _secret_str_value(value: object) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        return str(getter() or "")
    return str(value)


def _normalize_smtp_password(smtp_host: str, raw_password: str) -> str:
    cleaned = (raw_password or "").strip()
    host_lower = (smtp_host or "").strip().lower()
    if cleaned and ("gmail.com" in host_lower or "googlemail.com" in host_lower):
        return "".join(cleaned.split())
    return cleaned


_RESERVED_NON_ROUTABLE_TLDS = (".test", ".invalid", ".example", ".localhost", ".local")


def _normalize_recipients(to_emails: list[str] | tuple[str, ...]) -> list[str]:
    recipients: list[str] = []
    seen: set[str] = set()
    for raw in to_emails or []:
        if not isinstance(raw, str):
            continue
        cleaned = raw.replace("\r", "").replace("\n", "").strip()
        if not cleaned or "@" not in cleaned or " " in cleaned:
            continue
        _, _, domain = cleaned.partition("@")
        domain_lower = domain.lower()
        if domain_lower in {"example.com", "example.org", "example.net"} or domain_lower.endswith(
            _RESERVED_NON_ROUTABLE_TLDS
        ):
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            recipients.append(cleaned)
    return recipients


def send_admin_notification_email(
    to_emails: list[str],
    subject: str,
    plain_body: str,
    html_body: str,
) -> bool:
    """Send a multi-recipient admin notification email over STARTTLS SMTP.

    Returns False quietly when SMTP is unconfigured, when no valid recipients
    are provided, or when an SMTP/socket error occurs (logged without secrets).
    """
    recipients = _normalize_recipients(to_emails)
    if not recipients:
        return False

    try:
        settings = get_settings()
    except Exception as exc:
        logger.warning(
            "admin_notification_settings_unavailable error_type=%s",
            type(exc).__name__,
        )
        return False

    smtp_host = str(getattr(settings, "smtp_host", "") or "").strip()
    smtp_port = getattr(settings, "smtp_port", 587) or 587
    smtp_username = str(getattr(settings, "smtp_username", "") or "").strip()
    smtp_password = _normalize_smtp_password(
        smtp_host,
        _secret_str_value(getattr(settings, "smtp_password", None)),
    )
    smtp_from = str(getattr(settings, "smtp_from", "") or "").strip() or smtp_username

    if not smtp_host or not smtp_username or not smtp_password:
        return False

    if (
        os.environ.get("PYTEST_CURRENT_TEST")
        and smtplib.SMTP is _STDLIB_SMTP
        and getattr(smtplib.SMTP, "__init__", None) is _STDLIB_SMTP_INIT
        and getattr(smtplib.SMTP, "send_message", None) is _STDLIB_SMTP_SEND
    ):
        return False

    clean_subject = " ".join(str(subject or "").splitlines()).strip() or "[FinMind] Thông báo hệ thống"

    message = EmailMessage()
    message["Subject"] = clean_subject
    message["From"] = smtp_from
    message["To"] = ", ".join(recipients)
    message.set_content(plain_body or "")
    if html_body:
        message.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(
            smtp_host,
            int(smtp_port),
            timeout=20,
        ) as smtp:
            smtp.starttls()
            smtp.login(smtp_username, smtp_password)
            smtp.send_message(message)
        return True
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        logger.warning(
            "admin_notification_email_failed error_type=%s smtp_code=%s recipients=%d",
            type(exc).__name__,
            getattr(exc, "smtp_code", None),
            len(recipients),
        )
        return False
    except Exception as exc:
        logger.warning(
            "admin_notification_email_unexpected_error error_type=%s recipients=%d",
            type(exc).__name__,
            len(recipients),
        )
        return False


def send_reset_email(
    to_email: str, reset_url: str, otp_code: str | None = None
) -> None:
    settings = get_settings()

    message = EmailMessage()
    message["Subject"] = (
        f"[{otp_code}] Mã đặt lại mật khẩu FinMind"
        if otp_code
        else "Đặt lại mật khẩu FinMind"
    )
    message["From"] = settings.smtp_from
    message["To"] = to_email

    plain_lines = [
        "Xin chào,",
        "",
        "Bạn vừa yêu cầu đặt lại mật khẩu tài khoản trên hệ thống FinMind.",
    ]
    if otp_code:
        plain_lines.extend(
            [
                "",
                f"Mã xác nhận 6 chữ số của bạn là: {otp_code}",
                "(Nhập mã này trực tiếp trên trang Quên mật khẩu của FinMind)",
            ]
        )
    plain_lines.extend(
        [
            "",
            "Hoặc mở trang đặt lại mật khẩu tại địa chỉ:",
            reset_url,
            "",
            "Mã xác nhận và nút truy cập có hiệu lực trong 15 phút và chỉ dùng một lần.",
            "Nếu bạn không thực hiện yêu cầu này, vui lòng bỏ qua email.",
        ]
    )
    message.set_content("\n".join(plain_lines))

    safe_url = html.escape(reset_url, quote=True)
    otp_block = ""
    if otp_code:
        safe_code = html.escape(otp_code)
        otp_block = f"""
        <div style="margin:22px 0;padding:18px 16px;border-radius:12px;background:#eff5ff;border:1px dashed #93c5fd;text-align:center;">
          <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.06em;color:#475569;margin-bottom:8px;">
            Mã xác nhận 6 chữ số (nhập trên web)
          </div>
          <div style="font-family:'Courier New',Consolas,monospace;font-size:30px;font-weight:700;letter-spacing:8px;color:#126ee9;">
            {safe_code}
          </div>
        </div>
        """

    html_body = f"""<!DOCTYPE html>
<html lang="vi">
<body style="margin:0;padding:24px 12px;background:#f4f7fb;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#17263e;">
  <div style="max-width:480px;margin:0 auto;background:#ffffff;border:1px solid #e2e9f3;border-radius:16px;padding:32px 28px;">
    <div style="margin-bottom:20px;">
      <span style="display:inline-block;padding:6px 11px;border-radius:8px;background:#126ee9;color:#ffffff;font-weight:700;font-size:13px;letter-spacing:-0.2px;">
        FM · FinMind
      </span>
    </div>
    <h2 style="margin:0 0 10px;font-size:21px;line-height:1.35;color:#0e1623;">
      Yêu cầu đặt lại mật khẩu
    </h2>
    <p style="margin:0 0 16px;font-size:14px;line-height:1.65;color:#475569;">
      Bạn vừa yêu cầu đặt lại mật khẩu cho tài khoản FinMind. Bạn có thể nhập mã 6 chữ số bên dưới ngay trên trang web, hoặc bấm nút để mở thẳng trang đặt mật khẩu mới:
    </p>
    {otp_block}
    <div style="margin:22px 0;text-align:center;">
      <a href="{safe_url}" target="_blank" rel="noopener noreferrer"
         style="display:inline-block;padding:13px 24px;border-radius:10px;background:#126ee9;color:#ffffff;font-size:14px;font-weight:600;text-decoration:none;">
        Mở trang đặt lại mật khẩu trên Web &rarr;
      </a>
    </div>
    <p style="margin:18px 0 0;padding-top:16px;border-top:1px solid #edf1f7;font-size:12px;line-height:1.6;color:#64748b;">
      Mã xác nhận và nút trên có hiệu lực trong <strong>15 phút</strong> và chỉ sử dụng 1 lần.<br/>
      Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.
    </p>
  </div>
</body>
</html>
"""
    message.add_alternative(html_body, subtype="html")

    with smtplib.SMTP(
        settings.smtp_host,
        settings.smtp_port,
        timeout=20,
    ) as smtp:
        smtp.starttls()
        smtp.login(
            settings.smtp_username,
            _normalize_smtp_password(
                settings.smtp_host,
                _secret_str_value(settings.smtp_password),
            ),
        )
        smtp.send_message(message)
