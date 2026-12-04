import { useState } from "react";
import { ArrowLeft, ArrowRight, CircleAlert, KeyRound, LoaderCircle, Mail, MailCheck, ShieldCheck } from "lucide-react";
import AuthFrame from "../../shared/ui/AuthFrame.jsx";
import { Link, useNavigate } from "../../app/router.jsx";
import { PATHS } from "../../shared/paths.js";
import { apiForgotPassword, apiVerifyResetOtp } from "../../shared/api/authApi.js";
import "./forgotPassword.css";

export default function ForgotPasswordPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [otpSent, setOtpSent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  async function handleSubmit(event) {
    event?.preventDefault();
    if (loading || verifying) return;
    setErrorMessage("");
    setSuccessMessage("");

    if (!email.trim()) {
      setErrorMessage("Vui lòng nhập địa chỉ email của bạn.");
      return;
    }

    setLoading(true);
    try {
      const response = await apiForgotPassword(email.trim());
      setOtpCode("");
      setOtpSent(true);
      setSuccessMessage(
        response.message ||
          "Đã gửi mã xác nhận 6 chữ số và nút đặt lại mật khẩu đến hộp thư của bạn."
      );
    } catch (error) {
      setErrorMessage(
        error.message || "Không thể gửi yêu cầu đặt lại mật khẩu. Vui lòng thử lại."
      );
    } finally {
      setLoading(false);
    }
  }

  async function handleVerifyOtp(event) {
    event.preventDefault();
    if (verifying || loading) return;
    setErrorMessage("");
    const digits = otpCode.replace(/\D/g, "");
    if (digits.length !== 6) {
      setErrorMessage("Vui lòng nhập đủ mã xác nhận 6 chữ số từ email.");
      return;
    }

    setVerifying(true);
    try {
      const { recovery_token: recoveryToken } = await apiVerifyResetOtp(
        email.trim(),
        digits
      );
      navigate(
        `${PATHS.resetPassword}?email=${encodeURIComponent(email.trim().toLowerCase())}#token=${encodeURIComponent(recoveryToken)}`,
        { replace: true }
      );
    } catch (error) {
      setErrorMessage(
        error.message || "Mã xác nhận không đúng hoặc đã hết hạn."
      );
    } finally {
      setVerifying(false);
    }
  }

  return (
    <AuthFrame>
      <main className="fm-auth fm-password-recovery">
        <section className="fm-recovery-card" aria-labelledby="recovery-title">
          <div className="fm-recovery-icon" aria-hidden="true">
            <KeyRound size={25} strokeWidth={1.7} />
          </div>
          <h1 id="recovery-title">Quên mật khẩu?</h1>
          <p className="fm-recovery-description" id="recovery-description">
            Nhập email đã đăng ký. FinMind sẽ gửi mã xác nhận 6 chữ số và nút mở trang đặt lại mật khẩu qua email.
          </p>

          <form onSubmit={otpSent ? handleVerifyOtp : handleSubmit} aria-busy={loading || verifying} aria-describedby="recovery-description">
            <div className="fm-recovery-field">
              <label htmlFor="recovery-email">Địa chỉ email</label>
              <div className="fm-recovery-input">
                <Mail size={19} strokeWidth={1.7} aria-hidden="true" />
                <input
                  id="recovery-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  autoCapitalize="none"
                  spellCheck={false}
                  required
                  disabled={loading || verifying || otpSent}
                  value={email}
                  onChange={(event) => {
                    setEmail(event.target.value);
                    setErrorMessage("");
                    setSuccessMessage("");
                  }}
                  placeholder="ban@email.com"
                  aria-describedby={errorMessage ? "recovery-error" : undefined}
                />
              </div>
            </div>

            {successMessage && (
              <div className="fm-recovery-notice fm-recovery-success" role="status">
                <MailCheck size={20} aria-hidden="true" />
                <div>
                  <strong>Kiểm tra hộp thư của bạn</strong>
                  <p>{successMessage}</p>
                  <p className="fm-recovery-spam">
                    Bạn có thể nhập mã 6 chữ số ngay bên dưới hoặc bấm nút trong email (kiểm tra cả mục spam).
                  </p>
                </div>
              </div>
            )}

            {otpSent && (
              <div className="fm-recovery-field fm-recovery-otp-field">
                <label htmlFor="recovery-otp">Mã xác nhận 6 chữ số</label>
                <div className="fm-recovery-input">
                  <ShieldCheck size={19} strokeWidth={1.7} aria-hidden="true" />
                  <input
                    id="recovery-otp"
                    name="otp"
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    autoFocus
                    disabled={verifying || loading}
                    value={otpCode}
                    onChange={(event) => {
                      setOtpCode(event.target.value.replace(/\D/g, "").slice(0, 6));
                      setErrorMessage("");
                    }}
                    placeholder="Nhập mã 6 số (ví dụ: 482915)"
                    className="fm-recovery-otp-input"
                  />
                </div>
              </div>
            )}

            {errorMessage && (
              <div id="recovery-error" className="fm-recovery-notice fm-recovery-error" role="alert">
                <CircleAlert size={19} aria-hidden="true" />
                <p>{errorMessage}</p>
              </div>
            )}

            {otpSent ? (
              <>
                <button type="submit" className="fm-recovery-submit" disabled={verifying || loading}>
                  {verifying ? (
                    <>
                      <LoaderCircle size={18} className="fm-recovery-spinner" aria-hidden="true" />
                      Đang xác minh mã…
                    </>
                  ) : (
                    <>
                      Xác nhận mã &amp; Đặt mật khẩu mới
                      <ArrowRight size={18} aria-hidden="true" />
                    </>
                  )}
                </button>
                <div className="fm-recovery-secondary-actions">
                  <button
                    type="button"
                    className="fm-recovery-link-btn"
                    disabled={loading || verifying}
                    onClick={handleSubmit}
                  >
                    {loading ? "Đang gửi lại…" : "Gửi lại mã xác nhận"}
                  </button>
                  <span aria-hidden="true">·</span>
                  <button
                    type="button"
                    className="fm-recovery-link-btn"
                    disabled={loading || verifying}
                    onClick={() => {
                      setOtpSent(false);
                      setOtpCode("");
                      setErrorMessage("");
                      setSuccessMessage("");
                    }}
                  >
                    Đổi địa chỉ email
                  </button>
                </div>
              </>
            ) : (
              <button type="submit" className="fm-recovery-submit" disabled={loading}>
                {loading ? (
                  <>
                    <LoaderCircle size={18} className="fm-recovery-spinner" aria-hidden="true" />
                    Đang gửi mã xác nhận…
                  </>
                ) : (
                  <>
                    Gửi mã xác nhận
                    <ArrowRight size={18} aria-hidden="true" />
                  </>
                )}
              </button>
            )}
          </form>

          <div className="fm-recovery-footer">
            <Link to={PATHS.login}>
              <ArrowLeft size={17} aria-hidden="true" />
              Quay lại đăng nhập
            </Link>
          </div>
        </section>
      </main>
    </AuthFrame>
  );
}
