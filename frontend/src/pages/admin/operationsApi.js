import { authorizedHeaders } from "../../shared/api/authorization.js";

export async function getOperations(path, signal, options = {}) {
  const base = (import.meta.env?.VITE_API_BASE_URL || "").replace(/\/$/, "");
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) abort();
  const timer = setTimeout(abort, 15000);
  try {
    const response = await fetch(`${base}/api/v1/admin/ingestion${path}`, {
      method: options.method || "GET", body: options.body === undefined ? undefined : JSON.stringify(options.body),
      headers: authorizedHeaders(options.body === undefined ? {} : { "Content-Type": "application/json" }), signal: controller.signal, cache: "no-store",
    });
    if (!response.ok) throw new Error(response.status === 401 ? "Phiên đăng nhập hết hạn. Vui lòng đăng nhập lại."
      : response.status === 403 ? "Tài khoản không có quyền quản trị." : response.status === 409 ? "Cấu hình đã được người khác sửa. Hãy tải lại trước khi lưu."
      : response.status === 422 ? "Dữ liệu hoặc bộ lọc chưa hợp lệ. Kiểm tra lại các trường nhập."
      : response.status === 404 ? "Không tìm thấy bản ghi này." : "Không tải được dữ liệu quản trị. Hãy thử lại.");
    return await response.json();
  } catch (error) {
    if (controller.signal.aborted && !signal?.aborted) throw new Error("Tải dữ liệu quá thời gian. Hãy thử lại.");
    throw error;
  } finally { clearTimeout(timer); signal?.removeEventListener("abort", abort); }
}

export function localTime(value) {
  return value ? new Date(value).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" }) : "—";
}

export const STATE_LABELS = { PENDING: "Chờ duyệt", APPROVED: "Đã duyệt", INDEXED: "Đã xử lý",
  QUARANTINED: "Cần kiểm tra", REJECTED: "Đã từ chối", SUPERSEDED: "Đã thay bằng bản OCR",
  QUEUED: "Đang đợi", RUNNING: "Đang xử lý", ACTIVE: "Đã nạp xong", COMPLETED: "Hoàn tất",
  PARTIAL: "Có lỗi thu thập", FAILED: "Thất bại", INTERRUPTED: "Đã ngắt" };

export function userCode(userId) {
  if (!userId) return null;
  const hex = String(userId).replace(/[^0-9A-Za-z]/g, "").slice(0, 8).toUpperCase();
  return hex ? `USR-${hex}` : null;
}

export function userHandle(name, email, userId) {
  const cleanName = typeof name === "string" && name.trim() && !name.includes("@") ? name.trim() : "";
  let base = "";
  if (cleanName) {
    base = cleanName
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[đĐ]/g, "d")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
  } else if (typeof email === "string" && email.includes("@")) {
    const rawLocal = email.split("@")[0].toLowerCase();
    const stripped = rawLocal.replace(/[._-]+?\d{5,}$/, "").replace(/\d{4,}$/, "");
    base = (stripped || rawLocal).replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  }
  const code = userCode(userId);
  if (base && code) return `@${base} · ${code}`;
  if (base) return `@${base}`;
  return code || "Chưa ghi nhận";
}

export function userDisplayName(name, email, userId) {
  if (typeof name === "string" && name.trim() && !name.includes("@")) return name.trim();
  if (typeof email === "string" && email.includes("@")) {
    const rawLocal = email.split("@")[0];
    const stripped = rawLocal.replace(/[._-]+?\d{5,}$/, "").replace(/\d{4,}$/, "");
    const words = (stripped || rawLocal).split(/[._-]+/).filter(Boolean);
    if (words.length) {
      return words.map(w => w[0].toUpperCase() + w.slice(1)).join(" ");
    }
  }
  return userCode(userId) || "Người dùng hệ thống";
}

export function actorLabel(actor, actorName) {
  if (typeof actorName === "string" && actorName.trim() && !actorName.includes("@")) return actorName.trim();
  const raw = typeof actor === "string" ? actor.trim() : "";
  if (!raw) return "Hệ thống";
  if (raw === "scheduler") return "Lịch tự động";
  if (/^auto:crawl:/i.test(raw)) return "Hệ thống tự động (thu thập)";
  if (/^auto:/i.test(raw)) return "Hệ thống kiểm duyệt tự động";
  if (/^system:/i.test(raw)) return "Hệ thống";
  if (raw.includes("@")) return userDisplayName(actorName, raw);
  if (/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(raw)) return "Quản trị viên";
  return raw;
}
