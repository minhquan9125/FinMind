import { authorizedHeaders } from "../../shared/api/authorization.js";
const MESSAGES = {
  USER_NOT_FOUND: "Không tìm thấy người dùng.", USER_ACCESS_CHANGED: "Tài khoản đã thay đổi. Hãy tải lại trước khi lưu.",
  USER_ROLES_INVALID: "Chọn ít nhất một vai trò hợp lệ.",
  CANNOT_REMOVE_OWN_ADMIN_ACCESS: "Bạn không thể tự khóa hoặc gỡ quyền quản trị của chính mình.",
  LAST_ACTIVE_ADMIN_REQUIRED: "Hệ thống cần ít nhất một quản trị viên đang hoạt động.",
};
export async function usersRequest(path = "", signal, options = {}) {
  const base = (import.meta.env?.VITE_API_BASE_URL || "").replace(/\/$/, "");
  const controller = new AbortController(), abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) abort();
  const timer = setTimeout(abort, 15000);
  try {
    const response = await fetch(`${base}/api/v1/admin/users${path}`, {
      method: options.method || "GET", signal: controller.signal, cache: "no-store",
      headers: authorizedHeaders(options.body ? { "Content-Type": "application/json" } : {}),
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(MESSAGES[data?.detail] || (response.status === 401
      ? "Phiên đăng nhập đã hết hạn." : response.status === 403 ? "Bạn không có quyền quản lý người dùng."
      : response.status === 422 ? "Kiểm tra lại vai trò và lý do thay đổi." : "Không xử lý được tài khoản. Hãy thử lại."));
    return data;
  } catch (error) {
    if (controller.signal.aborted && !signal?.aborted) throw new Error("Tải người dùng quá thời gian. Hãy thử lại.");
    throw error;
  } finally { clearTimeout(timer); signal?.removeEventListener("abort", abort); }
}
