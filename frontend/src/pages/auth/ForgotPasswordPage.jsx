import { useState } from "react";
import { ArrowLeft, ArrowRight, CircleAlert, KeyRound, LoaderCircle, Mail, MailCheck } from "lucide-react";
import AuthFrame from "../../shared/ui/AuthFrame.jsx";
import { Link } from "../../app/router.jsx";
import { PATHS } from "../../shared/paths.js";
import { apiForgotPassword } from "../../shared/api/authApi.js";
import "./forgotPassword.css";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  async function handleSubmit(event) {
    event.preventDefault();
    if (loading) return;
    setErrorMessage("");
    setSuccessMessage("");

    if (!email.trim()) {
      setErrorMessage("Vui lòng nhập địa chỉ email của bạn.");
      return;
    }

    setLoading(true);
    try {
      const response = await apiForgotPassword(email.trim());
      setSuccessMessage(response.message || "Nếu email đã đăng ký, bạn sẽ nhận được liên kết đặt lại mật khẩu.");
    } catch (error) {
      setErrorMessage(error.message || "Không thể gửi yêu cầu đặt lại mật khẩu. Vui lòng thử lại.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthFrame>
      <main className="fm-auth fm-password-recovery">
        <section className="fm-recovery-card" aria-labelledby="recovery-title">
          <div className="fm-recovery-icon" aria-hidden="true"><KeyRound size={25} strokeWidth={1.7} /></div>
          <h1 id="recovery-title">Quên mật khẩu?</h1>
          <p className="fm-recovery-description" id="recovery-description">
            Nhập email đã đăng ký. FinMind sẽ gửi cho bạn hướng dẫn đặt lại mật khẩu.
          </p>

          <form onSubmit={handleSubmit} aria-busy={loading} aria-describedby="recovery-description">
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
                  disabled={loading}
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

            {errorMessage && <div id="recovery-error" className="fm-recovery-notice fm-recovery-error" role="alert">
              <CircleAlert size={19} aria-hidden="true" /><p>{errorMessage}</p>
            </div>}
            {successMessage && <div className="fm-recovery-notice fm-recovery-success" role="status">
              <MailCheck size={20} aria-hidden="true" />
              <div><strong>Kiểm tra hộp thư của bạn</strong><p>{successMessage}</p><p className="fm-recovery-spam">Bạn cũng có thể kiểm tra thư mục spam.</p></div>
            </div>}

            <button type="submit" className="fm-recovery-submit" disabled={loading}>
              {loading ? <><LoaderCircle size={18} className="fm-recovery-spinner" aria-hidden="true" />Đang gửi hướng dẫn…</> : <>{successMessage ? "Gửi lại hướng dẫn" : "Gửi hướng dẫn"}<ArrowRight size={18} aria-hidden="true" /></>}
            </button>
          </form>

          <div className="fm-recovery-footer">
            <Link to={PATHS.login}><ArrowLeft size={17} aria-hidden="true" />Quay lại đăng nhập</Link>
          </div>
        </section>
      </main>
    </AuthFrame>
  );
}
