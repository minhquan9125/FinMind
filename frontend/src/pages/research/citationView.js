export function safeSourceUrl(raw) {
  if (typeof raw !== 'string' || raw.length > 2048) return null;
  try {
    const url = new URL(raw);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

export function modeLabel(snapshot) {
  if (!snapshot) return 'Chưa bắt đầu hội thoại · Nhập câu hỏi rồi nhấn Gửi';
  return snapshot.execution_mode === 'LIVE'
    ? 'Nguồn dữ liệu thật · Xem nguồn và kỳ báo cáo trước khi sử dụng số liệu'
    : 'Dữ liệu mẫu · Chưa phải số liệu tài chính thật';
}

function cleanTitle(rawTitle, sourceType) {
  if (typeof rawTitle === 'string' && rawTitle.trim()) {
    return rawTitle
      .replace(/\(CONSOLIDATED\)/gi, '(Hợp nhất)')
      .replace(/\(SEPARATE\)/gi, '(Riêng lẻ)')
      .replace(/\(PARENT\)/gi, '(Công ty mẹ)')
      .replace(/\(UNKNOWN\)/gi, '')
      .trim();
  }
  if (sourceType === 'NEWS') return 'Bài tin';
  if (sourceType === 'BCTN' || sourceType === 'ANNUAL_REPORT') return 'Báo cáo thường niên';
  if (sourceType === 'COMPANY_PROFILE') return 'Hồ sơ doanh nghiệp';
  if (sourceType === 'PRICE_TREND') return 'Dữ liệu xu hướng giá';
  return 'Báo cáo tài chính';
}

function isReadableLocatorRow(row) {
  if (typeof row !== 'string') return false;
  const s = row.trim();
  if (!s) return false;
  // Filter raw observation UUIDs, COMPANY:column keys, and internal p1/p2 chunk keys
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) return false;
  if (/^[A-Z0-9]{2,10}:[a-z0-9_:-]+$/i.test(s)) return false;
  if (/^p\d+$/i.test(s)) return false;
  return true;
}

function derivePublisher(item, url) {
  const candidates = [
    item.locator?.provider,
    item.locator?.publisher,
    item.snapshot?.provider,
    url,
  ].map(v => String(v || '').toLowerCase());
  if (candidates.some(v => v.includes('cafef'))) return 'CafeF';
  if (candidates.some(v => v.includes('fireant'))) return 'FireAnt';
  return null;
}

function formatLocation(item) {
  const loc = item.locator || {};
  const page = loc.pdf_page ?? loc.source_page ?? loc.page ?? item.page_number;
  const rawPub = loc.published_at || item.stored_news?.published_at;
  let pubText = null;
  if (typeof rawPub === 'string' && rawPub.trim()) {
    const m = rawPub.trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) pubText = `Ngày đăng: ${m[3]}/${m[2]}/${m[1]}`;
  }
  const rawSection = typeof loc.section === 'string' ? loc.section.trim() : '';
  if (rawSection && rawSection !== 'Nội dung') {
    const cleanedSection = rawSection
      .replace(/\bCONSOLIDATED\b/gi, 'Hợp nhất')
      .replace(/\bSEPARATE\b/gi, 'Riêng lẻ');
    return page != null && !/trang/i.test(cleanedSection)
      ? `${cleanedSection} · Trang ${page}`
      : cleanedSection;
  }
  if (page != null) return `Trang ${page}`;
  if (pubText) return pubText;
  return rawSection || 'Đoạn nguồn';
}

function cleanPassage(raw) {
  if (typeof raw !== 'string' || !raw) return raw;
  const decoded = raw
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>');
  const lines = decoded.split(/\r?\n/);
  if (lines.length > 1 && /^Tin\s+\S+\s*\|/i.test(lines[0].trim())) {
    return lines.slice(1).join('\n').trim();
  }
  return decoded;
}

export function citationView(result) {
  if (result?.execution_mode !== 'LIVE') return [];
  if ((!result.evidence_packs && !result.evidence_pack?.evidence_packs && result.b1_decision !== 'COMPOUND' && result.scope?.source_type === 'PRICE') || result.presentation?.sources === 'HIDDEN') return [];
  const bound = new Set(result.answering?.status === 'DRAFT_READY'
    ? (result.answering.citations || []).map(c => c.evidence_id) : []);
  const numbers = new Map(result.answering?.status === 'DRAFT_READY'
    ? (result.answering.citations || []).filter(c => Number.isInteger(c.citation_number) && c.citation_number > 0)
      .map(c => [c.evidence_id, c.citation_number]) : []);
  const items = result.evidence_packs ? result.evidence_packs.flatMap(pack => pack.items || []) : result.evidence_pack?.items || [];
  const unique = [...new Map(items.map(item => [item.evidence_id, item])).values()];
  return unique.filter(item => item.source_verified === true && (item.source_type !== 'PRICE' || result.evidence_packs)
    && (result.presentation?.sources !== 'USED_LINKS' || bound.has(item.evidence_id))).map(item => {
    const resolvedUrl = safeSourceUrl(item.source_url) || safeSourceUrl(item.locator?.url)
      || safeSourceUrl(item.locator?.source_url) || safeSourceUrl(item.snapshot?.url);
    return {
      id: item.evidence_id,
      used: bound.has(item.evidence_id),
      citationNumber: numbers.get(item.evidence_id) ?? null,
      title: cleanTitle(item.title, item.source_type),
      publisher: derivePublisher(item, resolvedUrl),
      location: formatLocation(item),
      passage: cleanPassage(item.passage),
      rows: Array.isArray(item.locator?.row_keys) ? item.locator.row_keys.filter(isReadableLocatorRow) : [],
      url: resolvedUrl,
      sourceNote: item.source_type === 'PRICE_TREND' || item.snapshot?.kind === 'PRICE_TREND'
        ? 'Chỉ báo được tính từ lịch sử giá lưu trong FinMind; không phải bài báo.'
        : item.snapshot?.kind === 'FINANCIAL_HEALTH'
          ? 'Chỉ số được tính từ BCTC lưu trong FinMind. Liên kết tài liệu gốc chỉ hiển thị khi có trong bằng chứng.'
          : null,
      documentLinks: (item.snapshot?.health?.citations || []).filter(c => safeSourceUrl(c.url))
        .filter((c, index, all) => all.findIndex(other => other.url === c.url && other.page === c.page) === index)
        .map(c => ({ url: safeSourceUrl(c.url), title: c.title || 'BCTC gốc', page: c.page })),
      compact: item.source_type === 'NEWS',
    };
  });
}
