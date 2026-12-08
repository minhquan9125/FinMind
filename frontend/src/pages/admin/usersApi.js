import { authorizedHeaders } from "../../shared/api/authorization.js";

export const VISIBLE_ROLE_CODES = ["ADMINISTRATOR", "RESEARCHER"];

export const ROLE_LABELS = {
  ADMINISTRATOR: "Quản trị viên",
  RESEARCHER: "Người dùng",
};

export const ROLE_DESCRIPTIONS = {
  ADMINISTRATOR: "Toàn quyền hệ thống — bao gồm đầy đủ quyền quản trị người dùng, nguồn tin, kho dữ liệu, đánh giá và Chat AI.",
  RESEARCHER: "Tài khoản người dùng — sử dụng Chat AI phân tích tài chính và tra cứu thị trường, không vào trang Quản trị.",
};

export function roleName(role) {
  if (role === "ADMINISTRATOR") return ROLE_LABELS.ADMINISTRATOR;
  if (role === "RESEARCHER" || role === "DATA_ENGINEER" || role === "EVALUATOR") return ROLE_LABELS.RESEARCHER;
  return ROLE_LABELS[role] || role;
}

export function normalizeRoleSelection(roles = []) {
  return (roles || []).includes("ADMINISTRATOR") ? ["ADMINISTRATOR"] : ["RESEARCHER"];
}

export function formatUserRoles(roles = []) {
  if (!roles || !roles.length) return ROLE_LABELS.RESEARCHER;
  return roles.includes("ADMINISTRATOR") ? ROLE_LABELS.ADMINISTRATOR : ROLE_LABELS.RESEARCHER;
}

const MESSAGES = {
  USER_NOT_FOUND: "Không tìm thấy người dùng.",
  USER_ACCESS_CHANGED: "Tài khoản đã thay đổi. Hãy tải lại trước khi lưu.",
  USER_ROLES_INVALID: "Chọn ít nhất một vai trò hợp lệ.",
  CANNOT_REMOVE_OWN_ADMIN_ACCESS: "Bạn không thể tự khóa hoặc gỡ trực tiếp quyền quản trị của chính mình. Hãy dùng mục Bàn giao quyền Quản trị viên bên dưới.",
  LAST_ACTIVE_ADMIN_REQUIRED: "Hệ thống cần ít nhất một quản trị viên đang hoạt động. Bắt buộc phải đưa một người khác lên làm Quản trị viên trước rồi mới hủy đi.",
  REPLACEMENT_ADMIN_REQUIRED: "Vui lòng chọn một người dùng đang hoạt động khác để đưa lên làm Quản trị viên thay thế.",
  REPLACEMENT_USER_NOT_FOUND: "Không tìm thấy tài khoản người dùng được chọn để thay thế.",
  REPLACEMENT_USER_INACTIVE: "Tài khoản được chọn đang bị khóa. Hãy chọn một người dùng đang hoạt động để đưa lên làm Quản trị viên.",
  REPLACEMENT_ALREADY_ADMIN: "Người dùng được chọn đã là Quản trị viên. Hãy chọn một người dùng khác chưa có quyền Quản trị viên.",
  TARGET_NOT_ADMINISTRATOR: "Tài khoản này hiện không phải là Quản trị viên.",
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
