// Số đo định tuyến và kiểm tra nguồn của một lượt hỏi, lấy đúng từ details do backend ghi.
// Không suy diễn: thiếu dữ liệu (lượt cũ) thì trả null để trang giữ câu "chưa ghi nhận".

const ROUTES = { GRAPH: "Đồ thị tri thức (Neo4j)", VECTOR: "Tìm vector / BM25", BOTH: "Đồ thị rồi tìm nội dung", CLARIFY: "Hỏi lại người dùng" };
const ADAPTERS = { GRAPH: "Graph", CONTENT: "Nội dung (vector)" };
// Lượt không qua bộ định tuyến: đường xử lý do backend ghi và bộ nạp suy ra từ loại bằng chứng đã nạp thật.
const PATHS = { MARKET_LOOKUP: "Giá, xu hướng và phân tích đã lưu", PRICE_TREND: "Xu hướng giá (tính sẵn)", SCREENING: "Lọc mã theo dữ liệu",
  YOY_COMPARISON: "So cùng kỳ năm trước (tính sẵn)", SESSION_SUMMARY: "Tổng hợp hội thoại đã lưu", ASK_CLARIFICATION: "Hỏi lại người dùng",
  UNSUPPORTED: "Từ chối ngoài phạm vi", SEARCH: "Tìm trong kho tài liệu" };
const LOADERS = { NEWS: "Tin tức", PRICE: "Giá", PRICE_TREND: "Xu hướng giá", FINANCIAL_HEALTH: "Chỉ số BCTC", BCTC: "BCTC", BCTN: "Báo cáo thường niên",
  COMPANY_PROFILE: "Hồ sơ công ty" };
const CHECKS = { citation_binding: "Gắn trích dẫn vào nguồn", extractive_claim_check: "Kiểm tra luận điểm trích nguyên văn",
  support_quote_check: "Đoạn trích dẫn có thật trong nguồn", numeric_source_check: "Số liệu khớp dòng nguồn" };
const B3 = { b3_evidence_gate: "Evidence Gate (B3)", b3_answer_verification: "Answer Verification (B3)" };

export const routeLabel = route => ROUTES[route] || route || "Không xác định";

/** Phần định tuyến: tuyến, các bộ nạp, số lần gọi graph/vector, phân loại bằng chứng. */
export function routingView(details) {
  const router = details?.router;
  const types = Object.entries(details?.evidence_types || {}).map(([type, count]) => ({ type, count }));
  const calls = details?.retrieval_calls;
  if (!router && !types.length && !calls) return null;
  return {
    route: router ? routeLabel(router.route) : PATHS[details.path] || "Không qua bộ định tuyến Graph/Vector",
    adapters: router ? (router.adapters || []).map(name => ADAPTERS[name] || name)
      : [...new Set(types.map(({ type }) => LOADERS[type] || type))],
    graphCalls: router?.graph_calls ?? calls?.graph ?? null,
    vectorCalls: router?.vector_calls ?? calls?.vector ?? null,
    evidenceTypes: types.sort((a, b) => b.count - a.count),
  };
}

// Backend ghi mã trạng thái thay cho cách trả lời khi câu do AI viết.
const ANSWER_MODES = { SUCCESS: "AI viết từ nguồn", PARTIAL_CLAIMS: "AI viết từ nguồn, đã bỏ ý chưa kiểm chứng",
  SOURCE_EXTRACT: "Trích nguyên văn từ nguồn", SOURCE_EXTRACT_FALLBACK: "Trích nguyên văn từ nguồn (thay câu AI)",
  MARKET_QUOTE: "Báo giá theo dữ liệu", PRICE_ANALYTICS: "Tính từ dữ liệu giá", PRICE_TREND: "Xu hướng giá tính sẵn", SCREENING: "Lọc mã theo dữ liệu",
  YOY_COMPARISON: "So cùng kỳ tính sẵn", VERIFIED_FINANCIAL_OPERATION: "Số liệu BCTC có nguồn", NEWS_LIST: "Danh sách tin",
  SESSION_SUMMARY: "Tổng hợp hội thoại", SAVED_SOURCE_REFERENCE: "Dẫn lại nguồn của câu trước", GRAPH_RELATIONS: "Quan hệ từ đồ thị",
  GRAPH_SOURCE_CLAIMS: "Nhân sự theo tài liệu trong đồ thị", SOURCE_BOUND_ASSESSMENT_FACTS: "Dữ kiện có nguồn" };

/** Cách dựng câu trả lời; lượt không có câu trả lời nói rõ, kèm mã lý do nếu có. */
export function answerMode(row) {
  if (row.outcome !== "SUCCESS") return row.response_mode ? `Không có câu trả lời (${row.response_mode})` : "Không sinh câu trả lời";
  return ANSWER_MODES[row.response_mode] || row.response_mode || "Chưa ghi nhận";
}

const CORPUS_TYPES = ["NEWS", "BCTC", "BCTN", "COMPANY_PROFILE", "GRAPH", "CONTENT"];

/** Phiên kho tài liệu của lượt; câu chỉ dùng giá/số liệu tính sẵn thì không có phiên nào để ghi. */
export function corpusLabel(details) {
  if (details?.corpus_version_id) return details.corpus_version_id;
  return Object.keys(details?.evidence_types || {}).some(type => CORPUS_TYPES.includes(type))
    ? "Lượt cũ chưa lưu" : "Không dùng kho tài liệu";
}

/** Thời gian từng bước; bước không chạy nói rõ là không chạy, lượt cũ nói rõ là chưa đo. */
export function stepTimes(row) {
  const timings = row?.details?.timings || {}, measured = Boolean(row?.details?.retrieval_calls);
  const seconds = value => `${Number(value).toLocaleString("vi-VN", { maximumFractionDigits: 3 })} giây`;
  return {
    retrieval: timings.retrieval_seconds != null ? seconds(timings.retrieval_seconds) : measured ? "Không cần tìm bằng chứng" : "Lượt cũ chưa đo",
    answer: timings.answer_seconds != null ? seconds(timings.answer_seconds)
      : !(row?.calls || []).length ? "Không gọi AI (hệ thống tự dựng câu trả lời)" : measured ? "Chưa đo riêng" : "Lượt cũ chưa đo",
  };
}

/** Kiểm tra nguồn của B1: mỗi bước đang bật hay tắt, và có bản nháp bị bác không. */
export function groundingView(details) {
  const g = details?.grounding;
  if (!g) return null;
  return {
    status: g.status || null,
    reason: g.reason_code || null,
    citations: g.citations ?? 0,
    mode: g.response_mode || null,
    checks: Object.entries(CHECKS).filter(([key]) => key in (g.checks || {})).map(([key, label]) => ({ key, label, enabled: g.checks[key] })),
    rejectedReason: g.draft_rejected_reason || null,
  };
}

/** Hai thành phần B3: nếu manifest ghi tắt thì nói rõ là tắt, không phải "đạt" hay "chưa đo". */
export function b3View(details) {
  const flags = details?.b3 || {};
  return Object.entries(B3).filter(([key]) => key in flags).map(([key, label]) => ({ key, label, enabled: flags[key] }));
}

/**
 * Ba thẻ dịch vụ của trang Tổng quan (Graph, Evidence Gate, Verifier) từ tổng hợp trong ngày.
 * Chỉ nói điều đã đo: chưa có lượt nào được ghi nhận thì giữ trạng thái "chưa có dữ liệu".
 */
export function pipelineServices(pipeline, b3Runtime = null) {
  const none = { label: "Chưa có lượt hỏi", tone: "neutral" };
  const seen = pipeline?.requests_observed || 0;
  const b3 = pipeline?.b3 || {};
  const hasRuntime = typeof b3Runtime?.enabled === "boolean";
  const gateOn = hasRuntime ? b3Runtime.enabled : b3.b3_evidence_gate;
  const verifierOn = hasRuntime ? b3Runtime.enabled : b3.b3_answer_verification;
  const b3Label = flag => flag === undefined ? none.label : flag ? "Đang bật" : "Đang tắt";
  return [
    { id: "graph", name: "Graph Service", ...(seen ? { label: `${pipeline.graph_calls} lần hôm nay`, tone: pipeline.graph_calls ? "success" : "neutral" } : none),
      desc: seen ? `Trong ${seen} lượt hỏi được ghi nhận. Tuyến: ${Object.entries(pipeline.routes || {}).map(([route, n]) => `${route} ${n}`).join(", ") || "chưa có"}. Gọi vector: ${pipeline.vector_calls}.`
        : "Số lần Chat đọc đồ thị tri thức, đo theo từng lượt hỏi thật." },
    { id: "gate", name: "Evidence Gate", label: b3Label(gateOn), tone: gateOn ? "success" : "neutral",
      toggleB3: hasRuntime, b3Enabled: !!gateOn,
      desc: seen ? `Gate B3 ${gateOn === true ? "đang bật theo cấu hình" : gateOn === false ? "tắt theo cấu hình" : "chưa rõ"}. Kiểm tra nguồn của B1: ${pipeline.grounded_answers} câu trả lời có nguồn, ${pipeline.drafts_rejected_by_source_check} bản nháp Gemini bị bác.`
        : (gateOn ? "Evidence Gate B3 đang bật — lọc bằng chứng trước khi trả lời (áp dụng cho lượt hỏi tiếp theo)." : "Kiểm tra bằng chứng trước khi trả lời.") },
    { id: "verifier", name: "Verifier", label: b3Label(verifierOn), tone: verifierOn ? "success" : "neutral",
      toggleB3: hasRuntime, b3Enabled: !!verifierOn,
      desc: verifierOn === true ? "Answer Verification B3 đang bật — xác minh từng luận điểm của câu trả lời so với nguồn."
        : verifierOn === false ? "Answer Verification B3 tắt trong cấu hình nên chưa có tỷ lệ luận điểm được hỗ trợ."
        : "Xác minh luận điểm của câu trả lời so với nguồn." },
  ];
}
