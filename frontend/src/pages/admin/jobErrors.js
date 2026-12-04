const PHASES = {
  COLLECTING: 'Thu thập nguồn', LISTING: 'Lấy danh sách bài', FETCHING_ARTICLE: 'Đọc nội dung bài',
  SAVING_ARTICLES: 'Lưu bài đã thu thập', REVIEWING: 'Kiểm tra chất lượng nguồn',
  OCR: 'Đọc PDF / OCR', SOURCE_EXTRACTION: 'Trích xuất nội dung nguồn',
  INDEX: 'Tạo chỉ mục', INDEXING: 'Tạo chỉ mục', CHUNKING: 'Chia đoạn nội dung',
  EMBEDDING: 'Tạo vector', PUBLISHING: 'Nạp và chuyển corpus', CRAWL: 'Thu thập nguồn',
};
const MESSAGES = {
  WORKER_STOPPED: 'Worker đã dừng giữa chừng. Có thể tiếp tục hoặc chạy lại từ phần còn thiếu.',
  JOB_NOT_RUNNING: 'Job không còn ở trạng thái đang chạy nên không thể tiếp tục lưu bài.',
  ADMIN_INGEST_DATABASE_URL_REQUIRED: 'Worker chưa được cấu hình kết nối ghi vào cơ sở dữ liệu.',
  SHARED_BASE_CHANGED_REBUILD_REQUIRED: 'Corpus đang phục vụ đã thay đổi. Cần tạo lại chỉ mục trên corpus mới.',
  ANOTHER_JOB_IS_RUNNING: 'Một job khác đang xử lý; bước tiếp theo chưa thể bắt đầu.',
};

export function jobErrorView(details) {
  const detail = details?.error_detail || details?.pipeline?.error_detail;
  const code = detail?.code || details?.error || details?.code;
  if (!code) return null;
  return {
    code, phase: PHASES[detail?.phase || details?.phase] || detail?.phase || details?.phase || 'Chưa ghi nhận',
    message: MESSAGES[code] || detail?.message ||
      'Lần chạy này chỉ lưu loại lỗi; chưa có thông báo chi tiết để xác định nguyên nhân.',
    occurredAt: detail?.occurred_at || null, provider: detail?.provider || null,
    httpStatus: detail?.http_status || null,
  };
}
