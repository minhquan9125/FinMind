// Nhãn hiển thị cho trang Phiên bản kho dữ liệu (dữ liệu thật, chỉ đọc).

export const DOC_TYPE_LABELS = {
  FINANCIAL_STATEMENT: "Báo cáo tài chính", ANNUAL_REPORT: "Báo cáo thường niên", NEWS: "Tin tức",
  COMPANY_PROFILE: "Hồ sơ doanh nghiệp", PRICE_HISTORY: "Lịch sử giá", MARKET_INDEX: "Chỉ số thị trường",
  MARKET_SNAPSHOT: "Ảnh chụp thị trường", CORPORATE_DISCLOSURE: "Công bố thông tin",
  REFERENCE_SOURCE: "Nguồn trích dẫn lưu trữ",
};
const CORPUS_STATUS = { FROZEN: "Đã đóng băng", DRAFT: "Bản nháp", ARCHIVED: "Đã lưu trữ", RETIRED: "Đã thu hồi" };
const INDEX_STATUS = { ACTIVE: "Đang hoạt động", BUILDING: "Đang xây dựng", FAILED: "Lỗi", ARCHIVED: "Đã lưu trữ", RETIRED: "Đã thu hồi" };

export const docTypeLabel = type => DOC_TYPE_LABELS[type] || type || "Không rõ";
export const corpusStatusLabel = status => CORPUS_STATUS[status] || status || "Không rõ";
export const indexStatusLabel = status => INDEX_STATUS[status] || status || "Chưa có chỉ mục";
export const shortId = id => (typeof id === "string" ? id.slice(0, 8) : "—");

/** Chuyển nhãn kỹ thuật (keepall-uuid, admin-uuid...) sang tên tiếng Việt dễ hiểu, không lộ mã hash/UUID. */
export function corpusTitle(item) {
  const raw = typeof item?.version_label === "string" ? item.version_label.trim() : "";
  if (!raw) return item?.serving ? "Phiên kho dữ liệu đang phục vụ" : "Phiên kho dữ liệu đóng băng";
  if (/^keepall-[0-9a-f-]+$/i.test(raw)) return "Bản gộp kho dữ liệu định kỳ";
  if (/^admin-[0-9a-f-]+$/i.test(raw)) return "Bản cập nhật tin tức quản trị";
  const vMatch = raw.match(/^corpus-v(\d+)$/i);
  if (vMatch) return `Kho dữ liệu nền tảng (v${vMatch[1]})`;
  if (/^[0-9a-f]{8}(?:-[0-9a-f]{4}){1,3}-[0-9a-f-]*$/i.test(raw) || /[0-9a-f]{8}-[0-9a-f]{4}/i.test(raw) || /^[a-z0-9_-]*-[0-9a-f]{8,}$/i.test(raw)) {
    return item?.serving ? "Phiên kho dữ liệu đang phục vụ" : "Bản sao lưu kho dữ liệu";
  }
  return raw;
}

/** Ẩn chuỗi ghi chú kỹ thuật nội bộ (WBS16, manifest JSON, sha256...) và thay bằng mô tả tiếng Việt rõ nghĩa. */
export function corpusDescription(description) {
  const raw = typeof description === "string" ? description.trim() : "";
  if (!raw) return "";
  if (/^WBS\d+\b|chunk membership|locator snapshots|manifest JSON|canonical manifest payload/i.test(raw)) {
    return "Dữ liệu và văn bản trong phiên đã được đóng băng và đối chiếu toàn vẹn trước khi phục vụ tra cứu.";
  }
  return raw;
}

/** Làm gọn đường dẫn mô hình nội bộ (nếu có) thành tên mô hình dễ đọc. */
export function embeddingModelLabel(model) {
  const raw = typeof model === "string" ? model.trim() : "";
  if (!raw) return "—";
  return raw.replace(/^(?:\/?app\/|\/)?models\//i, "");
}

/** Tông màu huy hiệu: chỉ mục hoạt động là xanh, đang xây dựng là vàng, còn lại trung tính. */
export function indexTone(status) {
  if (status === "ACTIVE") return "success";
  if (status === "BUILDING") return "warning";
  if (status === "FAILED") return "error";
  return "neutral";
}

/** Các loại tài liệu của một phiên, nhiều nhất trước, dạng [{type,label,count}]. */
export function typeBreakdown(byType) {
  return Object.entries(byType || {})
    .map(([type, count]) => ({ type, label: docTypeLabel(type), count: Number(count) }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "vi"));
}

/** Phiên đang phục vụ Chat lên đầu, còn lại giữ nguyên thứ tự backend (mới nhất trước). */
export function servingFirst(items) {
  return [...(items || [])].sort((a, b) => Number(!!b.serving) - Number(!!a.serving));
}

export function pageLabel(page) {
  if (!page?.total) return "0 tài liệu";
  return `${page.offset + 1}–${Math.min(page.offset + page.limit, page.total)} / ${page.total.toLocaleString("vi-VN")}`;
}

/** Phiên cũ đã dọn gọn vector (chỉ còn mỏ neo trích dẫn) không thể khôi phục để phục vụ Chat. */
export const isCitationArchiveOnly = item =>
  Boolean(item && !item.serving && ["ARCHIVED", "RETIRED"].includes(item.index_status));

/** Thao tác khả dụng cho một phiên, theo trạng thái thật. Phiên đang phục vụ không được lưu trữ. */
export function availableActions(item) {
  if (!item) return [];
  const actions = [];
  if (!item.serving && item.servable) {
    actions.push({ id: "serve", label: "Chuyển Chat sang phiên này", tone: "primary",
      confirm: "Chuyển Chat sang phiên dữ liệu đã chọn? Mọi người dùng chung backend này sẽ hỏi trên dữ liệu của phiên đó. Có thể chuyển lại bất cứ lúc nào." });
  }
  if (item.status === "FROZEN" && !item.serving) {
    actions.push({ id: "archive", label: "Lưu trữ", tone: "secondary",
      confirm: "Lưu trữ phiên dữ liệu này? Phiên đã lưu trữ không thể phục vụ Chat cho tới khi khôi phục." });
  }
  if (item.status === "ARCHIVED" && !isCitationArchiveOnly(item) && item.index_status !== "FAILED") {
    actions.push({ id: "restore", label: "Khôi phục", tone: "secondary",
      confirm: "Khôi phục phiên dữ liệu này về trạng thái đã đóng băng?" });
  }
  return actions;
}

const ACTION_ERRORS = {
  CORPUS_NOT_FOUND: "Không tìm thấy phiên này.",
  CORPUS_NOT_SERVABLE: "Phiên này chưa phục vụ được: cần đã đóng băng, chỉ mục đang hoạt động và có manifest.",
  ALREADY_SERVING: "Chat đang dùng phiên này rồi.",
  CORPUS_IN_USE: "Phiên đang được Chat dùng hoặc là phiên nền mặc định nên không lưu trữ được.",
  CORPUS_STATE_CHANGED: "Trạng thái phiên vừa thay đổi. Làm mới rồi thử lại.",
  ADMIN_INGEST_DATABASE_URL_REQUIRED: "Chưa cấu hình kết nối ghi database cho admin.",
  CORPUS_UNAVAILABLE: "Chưa kết nối được database. Thử lại sau.",
};
export const actionErrorMessage = (code, status) =>
  ACTION_ERRORS[code] || (status === 401 ? "Phiên đăng nhập hết hạn." : status === 403 ? "Tài khoản không có quyền quản trị." : "Thao tác không thành công.");

export function actionSuccessMessage(id, result) {
  if (id === "serve") return `Chat đã chuyển sang phiên dữ liệu đã chọn${result?.warmed ? "" : ". Câu hỏi đầu tiên có thể chậm hơn vì còn nạp bộ nhớ tìm kiếm"}.`;
  if (id === "archive") return "Đã lưu trữ phiên dữ liệu.";
  return "Đã khôi phục phiên dữ liệu.";
}
