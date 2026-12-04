import html
import smtplib
from email.message import EmailMessage

from ..core.config import get_settings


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
            settings.smtp_password.get_secret_value(),
        )
        smtp.send_message(message)
