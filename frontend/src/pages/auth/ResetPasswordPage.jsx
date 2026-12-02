import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Check, CircleAlert, Eye, EyeOff, LoaderCircle, LockKeyhole, ShieldCheck } from "lucide-react";
import AuthFrame from "../../shared/ui/AuthFrame.jsx";
import { Link, useLocation, useNavigate, useSearchParams } from "../../app/router.jsx";
import { PATHS } from "../../shared/paths.js";
import { apiResetPassword } from "../../shared/api/authApi.js";
import "./forgotPassword.css";
import "./resetPassword.css";

function PasswordField({ id, label, value, onChange, disabled, hint, error }) {
  const [visible, setVisible] = useState(false);
  const descriptions = [hint && `${id}-hint`, error && "reset-error"].filter(Boolean).join(" ") || undefined;
  return <div className="fm-recovery-field">
    <label htmlFor={id}>{label}</label>
    <div className="fm-recovery-input">
      <LockKeyhole size={18} strokeWidth={1.7} aria-hidden="true" />
      <input id={id} name={id} type={visible ? "text" : "password"} autoComplete="new-password"
        required minLength={8} maxLength={128} disabled={disabled} value={value}
        placeholder={hint ? "Nhập mật khẩu mới" : "Nhập lại mật khẩu mới"}
        aria-describedby={descriptions} onChange={(event) => onChange(event.target.value)} />
      <button type="button" className="fm-reset-visibility" disabled={disabled}
        aria-label={`${visible ? "Ẩn" : "Hiện"} ${label.toLowerCase()}`} aria-pressed={visible}
        aria-controls={id} onClick={() => setVisible(!visible)}>
        {visible ? <EyeOff size={19} aria-hidden="true" /> : <Eye size={19} aria-hidden="true" />}
      </button>
    </div>
    {hint && <p id={`${id}-hint`} className="fm-reset-hint">{hint}</p>}
  </div>;
}

export default function ResetPasswordPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const token = new URLSearchParams(location.hash.slice(1)).get("token") || searchParams.get("token") || "";
  const email = searchParams.get("email") || "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const [successMessage, setSuccessMessage] = useState("");

  useEffect(() => {
    if (!successMessage) return;
    const timer = setTimeout(() => navigate(PATHS.login, {
      replace: true,
      state: { message: "Đặt lại mật khẩu thành công. Vui lòng đăng nhập bằng mật khẩu mới.", email },
    }), 2000);
    return () => clearTimeout(timer);
  }, [successMessage, navigate, email]);

  async function handleSubmit(event) {
    event.preventDefault();
    if (loading || successMessage) return;
    setErrorMessage("");
    if (!token) {
      setErrorMessage("Liên kết đặt mật khẩu không hợp lệ. Vui lòng yêu cầu liên kết mới.");
      return;
    }
    if (newPassword.length < 8) {
      setErrorMessage("Mật khẩu mới phải có ít nhất 8 ký tự.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorMessage("Xác nhận mật khẩu mới không khớp.");
      return;
    }
    setLoading(true);
    try {
      const response = await apiResetPassword(token, newPassword, confirmPassword);
      setSuccessMessage(response.message || "Đặt lại mật khẩu thành công.");
      setNewPassword("");
      setConfirmPassword("");
    } catch (error) {
      setErrorMessage(error.message || "Không thể đặt lại mật khẩu. Vui lòng thử lại.");
    } finally {
      setLoading(false);
    }
  }

  return <AuthFrame>
    <main className="fm-auth fm-password-recovery fm-password-reset">
      <section className="fm-recovery-card" aria-labelledby="reset-title">
        <div className="fm-recovery-icon" aria-hidden="true">
          {successMessage ? <ShieldCheck size={26} strokeWidth={1.7} /> : <LockKeyhole size={25} strokeWidth={1.7} />}
        </div>
        <h1 id="reset-title">{successMessage ? "Mật khẩu đã được cập nhật" : "Đặt lại mật khẩu"}</h1>
        <p className="fm-recovery-description" id="reset-description">
          {successMessage ? "Bạn có thể đăng nhập FinMind bằng mật khẩu mới." : "Tạo mật khẩu mới để tiếp tục sử dụng FinMind."}
        </p>

        {successMessage ? <div className="fm-reset-complete" role="status">
          <div className="fm-recovery-notice fm-recovery-success">
            <Check size={20} aria-hidden="true" />
            <div><strong>{successMessage}</strong><p>Đang chuyển đến trang đăng nhập…</p></div>
          </div>
          <Link to={PATHS.login} className="fm-recovery-submit">Đăng nhập<ArrowRight size={18} aria-hidden="true" /></Link>
        </div> : !token ? <div className="fm-reset-invalid">
          <div className="fm-recovery-notice fm-recovery-error" role="alert">
            <CircleAlert size={19} aria-hidden="true" />
            <p>Thiếu liên kết đặt lại mật khẩu. Hãy mở liên kết trong email hoặc yêu cầu liên kết mới.</p>
          </div>
          <Link to={PATHS.forgotPassword} className="fm-recovery-submit">Yêu cầu liên kết mới<ArrowRight size={18} aria-hidden="true" /></Link>
        </div> : <form onSubmit={handleSubmit} aria-busy={loading} aria-describedby="reset-description">
          <PasswordField id="reset-password" label="Mật khẩu mới" value={newPassword}
            onChange={(value) => { setNewPassword(value); setErrorMessage(""); }} disabled={loading} error={errorMessage}
            hint="Ít nhất 8 ký tự, gồm chữ hoa, chữ thường, số và ký tự đặc biệt." />
          <PasswordField id="reset-confirmation" label="Xác nhận mật khẩu mới" value={confirmPassword}
            onChange={(value) => { setConfirmPassword(value); setErrorMessage(""); }} disabled={loading} error={errorMessage} />
          {errorMessage && <div id="reset-error" className="fm-recovery-notice fm-recovery-error" role="alert">
            <CircleAlert size={19} aria-hidden="true" /><p>{errorMessage}</p>
          </div>}
          <button type="submit" className="fm-recovery-submit" disabled={loading}>
            {loading ? <><LoaderCircle size={18} className="fm-recovery-spinner" aria-hidden="true" />Đang lưu mật khẩu…</> : <>Lưu mật khẩu mới<ArrowRight size={18} aria-hidden="true" /></>}
          </button>
          {errorMessage && <Link to={PATHS.forgotPassword} className="fm-reset-retry">Yêu cầu liên kết đặt lại mới</Link>}
        </form>}

        {!successMessage && <div className="fm-recovery-footer">
          <Link to={PATHS.login}><ArrowLeft size={17} aria-hidden="true" />Quay lại đăng nhập</Link>
        </div>}
      </section>
    </main>
  </AuthFrame>;
}
