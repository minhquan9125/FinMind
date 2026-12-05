// Hiển thị phạm vi hội thoại và gợi ý theo lượt, chỉ dựa trên phản hồi backend.
// Không tự suy luận dữ liệu tài chính; khóa bắt đầu bằng "_" là trạng thái nội bộ nên bỏ qua.

const METRIC_LABELS = {
  TOTAL_ASSETS: 'Tổng tài sản',
  CURRENT_ASSETS: 'Tài sản ngắn hạn',
  NON_CURRENT_ASSETS: 'Tài sản dài hạn',
  CASH_AND_CASH_EQUIVALENTS: 'Tiền và tương đương tiền',
  SHORT_TERM_INVESTMENTS: 'Đầu tư tài chính ngắn hạn',
  SHORT_TERM_RECEIVABLES: 'Phải thu ngắn hạn',
  INVENTORIES: 'Hàng tồn kho',
  FIXED_ASSETS: 'Tài sản cố định',
  SHORT_TERM_LOANS_AND_FINANCE_LEASES: 'Nợ vay ngắn hạn',
  LONG_TERM_LOANS_AND_FINANCE_LEASES: 'Nợ vay dài hạn',
  CURRENT_LIABILITIES: 'Nợ ngắn hạn',
  NON_CURRENT_LIABILITIES: 'Nợ dài hạn',
  TOTAL_LIABILITIES: 'Tổng nợ phải trả',
  OWNERS_EQUITY: 'Vốn chủ sở hữu',
  TOTAL_EQUITY: 'Vốn chủ sở hữu',
  CHARTER_CAPITAL: 'Vốn điều lệ',
  RETAINED_EARNINGS: 'LNST chưa phân phối',
  NET_REVENUE: 'Doanh thu thuần',
  GROSS_REVENUE: 'Doanh thu bán hàng',
  GROSS_PROFIT: 'Lợi nhuận gộp',
  OPERATING_PROFIT: 'Lợi nhuận thuần HĐKD',
  PROFIT_BEFORE_TAX: 'Lợi nhuận trước thuế',
  PROFIT_AFTER_TAX: 'Lợi nhuận sau thuế',
  PARENT_NET_PROFIT: 'LNST cổ đông công ty mẹ',
  BASIC_EARNINGS_PER_SHARE: 'EPS cơ bản',
  DILUTED_EARNINGS_PER_SHARE: 'EPS pha loãng',
  CASH_FLOW_OPERATING: 'Dòng tiền kinh doanh',
  CASH_FLOW_INVESTING: 'Dòng tiền đầu tư',
  CASH_FLOW_FINANCING: 'Dòng tiền tài chính',
  NET_INTEREST_INCOME: 'Thu nhập lãi thuần',
  TOTAL_OPERATING_INCOME: 'Tổng thu nhập hoạt động',
  CUSTOMER_LOANS_NET: 'Cho vay khách hàng',
  CUSTOMER_DEPOSITS: 'Tiền gửi khách hàng',
  CREDIT_LOSS_PROVISION: 'Chi phí dự phòng rủi ro tín dụng',
  ROE: 'ROE',
  ROA: 'ROA',
  NIM: 'NIM',
  PE: 'P/E',
  PB: 'P/B',
  GROSS_MARGIN: 'Biên lợi nhuận gộp',
  NET_PROFIT_MARGIN: 'Biên lợi nhuận ròng',
  COST_TO_INCOME: 'Tỷ lệ CIR',
  NPL_RATIO: 'Tỷ lệ nợ xấu',
  DEBT_TO_EQUITY: 'Hệ số Nợ/VCSH',
  CURRENT_RATIO: 'Hệ số thanh toán hiện hành',
  QUICK_RATIO: 'Hệ số thanh toán nhanh',
  MARKET_CAP: 'Vốn hóa thị trường',
  DIVIDEND_YIELD: 'Tỷ suất cổ tức',
  LAST_PRICE: 'Giá gần nhất',
};
const SOURCE_LABELS = {
  BCTC: 'Báo cáo tài chính',
  FINANCIAL_STATEMENT: 'Báo cáo tài chính',
  NEWS: 'Tin tức',
  RAW_PAYLOADS: 'Tin tức',
  PRICE: 'Giá cổ phiếu',
  PRICE_TREND: 'Xu hướng giá',
  MARKET_INDEX: 'Chỉ số thị trường',
  BCTN: 'Báo cáo thường niên',
  ANNUAL_REPORT: 'Báo cáo thường niên',
  MARKET_ANALYSIS: 'Phân tích thị trường',
  COMPANY_PROFILE: 'Hồ sơ doanh nghiệp',
  COMPANY_OVERVIEW: 'Tổng quan doanh nghiệp',
  FINANCIAL_HEALTH: 'Sức khỏe tài chính',
  CONTENT: 'Tài liệu doanh nghiệp',
  REFERENCE_SOURCE: 'Nguồn đối chiếu',
};

const rawText = value => typeof value === 'string' && value.trim() ? value.trim() : null;
const text = value => typeof value === 'string' && value.trim() ? value.trim().slice(0, 40) : null;

function metricLabel(code) {
  const raw = rawText(code);
  if (!raw) return null;
  if (METRIC_LABELS[raw]) return METRIC_LABELS[raw];
  if (/^[A-Z][A-Z0-9_]{3,}$/.test(raw)) return 'Chỉ tiêu tài chính';
  return raw.slice(0, 40);
}

function sourceLabel(code) {
  const raw = rawText(code);
  if (!raw) return null;
  if (SOURCE_LABELS[raw]) return SOURCE_LABELS[raw];
  if (/^[A-Z][A-Z0-9_]{2,}$/.test(raw)) return 'Kho dữ liệu FinMind';
  return raw.slice(0, 40);
}

function periodLabel(value) {
  const raw = rawText(value);
  if (!raw) return null;
  if (raw === 'LATEST_AVAILABLE_PERIOD') return 'Kỳ mới nhất';
  const quarter = raw.match(/^(\d{4})-Q([1-4])$/);
  if (quarter) return `Quý ${quarter[2]}/${quarter[1]}`;
  const fullYear = raw.match(/^(\d{4})(?:-YEAR)?$/);
  if (fullYear) return `Năm ${fullYear[1]}`;
  const yearMonth = raw.match(/^(\d{4})-(\d{2})$/);
  if (yearMonth) return `Tháng ${yearMonth[2]}/${yearMonth[1]}`;
  const day = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (day) return `${day[3]}/${day[2]}/${day[1]}`;
  return raw.slice(0, 40);
}

export function cleanContextBanner(rawContext) {
  const raw = rawText(rawContext);
  if (!raw) return 'Nhập câu hỏi để bắt đầu. Bạn có thể hỏi về doanh nghiệp, báo cáo tài chính, giá cổ phiếu hoặc tin tức.';
  return raw
    .replace(/\bLATEST_AVAILABLE_PERIOD\b/g, 'Kỳ mới nhất')
    .replace(/\b([A-Z][A-Z0-9_]{2,})\b/g, token => SOURCE_LABELS[token] || METRIC_LABELS[token] || token);
}

/** Phạm vi của lượt trả lời gần nhất, dạng [{key,label,value}] chỉ gồm trường backend đã xác định. */
export function scopeChips(result) {
  const scope = result?.scope;
  if (!scope || typeof scope !== 'object') return [];
  const chips = [];
  const companies = (Array.isArray(scope.companies) ? scope.companies : []).map(text).filter(Boolean).slice(0, 4);
  if (companies.length) chips.push({ key: 'companies', label: 'Mã', value: companies.join(', ') });
  const periods = (Array.isArray(scope.periods) ? scope.periods : []).map(periodLabel).filter(Boolean).slice(0, 4);
  if (periods.length) chips.push({ key: 'periods', label: 'Kỳ', value: periods.join(', ') });
  const metric = metricLabel(scope.metric_code);
  if (metric) chips.push({ key: 'metric', label: 'Chỉ tiêu', value: metric });
  const source = sourceLabel(scope.source_type);
  if (source) chips.push({ key: 'source', label: 'Nguồn', value: source });
  return chips;
}

const SUPPORT = 'Hiện tại FinMind tra cứu được giá cổ phiếu, tin tức theo mã và thời gian, '
  + 'và chỉ tiêu báo cáo tài chính theo mã, kỳ và chỉ tiêu cụ thể.';
const EXPLANATIONS = {
  SOURCE_NOT_AVAILABLE: 'Nội dung báo cáo thường niên dạng PDF chưa được đưa vào luồng chat này. '
    + 'Bạn có thể hỏi số liệu trong báo cáo tài chính, tin tức hoặc giá của công ty đó.',
  NO_DATA: 'Kho dữ liệu chưa có đoạn nguồn khớp đúng mã, kỳ và chỉ tiêu bạn hỏi. '
    + 'Thử đổi kỳ, đổi chỉ tiêu hoặc hỏi cụ thể hơn. ' + SUPPORT,
  AMBIGUOUS_PERIOD: 'Mỗi lượt chỉ tra một kỳ. Bạn hãy chọn một quý hoặc một năm, hoặc hỏi lần lượt từng kỳ.',
  SCOPE_TOO_LARGE: 'Câu hỏi bao quát nhiều nội dung. Hãy thu hẹp theo một mã, một kỳ và một chỉ tiêu.',
  UNSUPPORTED: 'Câu hỏi này nằm ngoài phạm vi hỗ trợ. ' + SUPPORT,
  BUDGET_EXCEEDED: 'Hệ thống đã chạm giới hạn số lượt tạo câu trả lời. Bạn có thể xem nguồn ứng viên hoặc thử lại sau.',
};

/** Lời giải thích phạm vi hỗ trợ cho các kết quả "không trả lời được"; null nếu không cần. */
const NEWS_NO_DATA = 'Kho tin tức chưa có bài phù hợp với mã và khoảng thời gian bạn hỏi. '
  + 'Dữ liệu tin có thể chưa cập nhật tới ngày gần đây; thử hỏi một ngày hoặc một tháng cụ thể.';

export function outcomeNotice(result) {
  if (!result) return null;
  const { status, reason_code: reason } = result;
  if (status === 'NO_DATA' && (!reason || reason === 'NO_DATA')) {
    return result.scope?.source_type === 'NEWS' ? NEWS_NO_DATA : EXPLANATIONS.NO_DATA;
  }
  // A specific reason (e.g. PRICE_UNIT_UNVERIFIED) already has its own accurate backend message.
  if (reason && EXPLANATIONS[reason] && status !== 'EVIDENCE_READY') return EXPLANATIONS[reason];
  if (!reason && ['UNSUPPORTED', 'BUDGET_EXCEEDED'].includes(status)) return EXPLANATIONS[status];
  return null;
}

/**
 * Gợi ý bước tiếp theo, chỉ dùng cụm từ chat đã hỗ trợ và chỉ dựa trên phạm vi backend trả về.
 * Không hiện khi đang có menu làm rõ (đã có nút riêng) hoặc khi kết quả là lỗi.
 */
export function followUps(result, hasChoices = false) {
  if (!result || hasChoices) return [];
  if (Array.isArray(result.suggestions)) {
    const seen = new Set();
    const custom = result.suggestions.filter(item => {
      if (!item || typeof item.id !== 'string' || !item.id.trim() || seen.has(item.id) ||
          typeof item.label !== 'string' || !item.label.trim() || item.label.trim().length > 80 ||
          typeof item.reply !== 'string' || !item.reply.trim() || item.reply.trim().length > 200) return false;
      seen.add(item.id);
      return true;
    }).slice(0, 3).map(item => ({ id: item.id, label: item.label.trim(), reply: item.reply.trim() }));
    if (custom.length > 0) return custom;
  }
  if (!['DRAFT_READY', 'SOURCE_EXTRACT_FALLBACK', 'EVIDENCE_READY', 'NO_DATA'].includes(result.status)) return [];
  const scope = result.scope || {};
  const company = text((Array.isArray(scope.companies) ? scope.companies : [])[0]);
  const items = [];
  if (result.status !== 'NO_DATA' && result.evidence_pack?.items?.length && scope.source_type !== 'PRICE') {
    items.push({ id: 'source', label: 'Xem nguồn', reply: 'Nguồn đâu?' });
  }
  if (company) {
    if (scope.source_type !== 'NEWS') items.push({ id: 'news', label: `Tin tức mới về ${company}`, reply: `Tin tức ${company} mới nhất` });
    if (scope.source_type !== 'PRICE') items.push({ id: 'price', label: `Giá ${company} hiện tại`, reply: `Giá ${company} hiện tại` });
  }
  return items.slice(0, 3);
}
