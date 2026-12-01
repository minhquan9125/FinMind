export const relationNames = {
  HAS_SUBSIDIARY: 'Công ty con', HAS_ASSOCIATE: 'Công ty liên kết', OWNS_SHARES: 'Sở hữu cổ phần',
  COOPERATES_WITH: 'Hợp tác', HOLDS_ROLE: 'Giữ chức vụ', APPOINTS: 'Bổ nhiệm',
  DISMISSES: 'Miễn nhiệm', INVOLVES: 'Tham gia sự kiện', FORMER_ROLE: 'Từng giữ chức vụ',
  RESIGNS: 'Từ nhiệm', REQUESTS_RESIGNATION: 'Đề nghị từ nhiệm',
};
export const entityNames = { Company: 'Doanh nghiệp', Person: 'Nhân sự', Event: 'Sự kiện' };
export function relationLabel(edge) {
  const position = edge.attributes?.position;
  return position && ['HOLDS_ROLE', 'FORMER_ROLE', 'RESIGNS', 'REQUESTS_RESIGNATION', 'APPOINTS', 'DISMISSES'].includes(edge.type)
    ? `${relationNames[edge.type]}: ${position}` : relationNames[edge.type] || edge.type;
}
export function displayDate(value) {
  if (!value) return 'Chưa rõ thời điểm';
  const match = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(value);
  return match ? (match[3] ? `${match[3]}/${match[2]}/${match[1]}` : `${match[2]}/${match[1]}`) : value;
}
// A legacy version without a publication timestamp cannot be ranked as newest.
export function defaultVersion(versions) {
  if (versions.length === 1) return versions[0].graph_version_id;
  if (!versions.length || versions.some(v => !v.published_at || !Number.isFinite(Date.parse(v.published_at)))) return '';
  return [...versions].sort((a,b) => Date.parse(b.published_at)-Date.parse(a.published_at) || a.graph_version_id.localeCompare(b.graph_version_id))[0].graph_version_id;
}

// Fit only after actual container size changes; polling must preserve the user's view.
export function watchGraphSize(element, getNetwork, Observer = ResizeObserver) {
  let timer;
  let { width, height } = element.getBoundingClientRect();
  const observer = new Observer(entries => {
    const rect = entries[0]?.contentRect;
    if (!rect || rect.width <= 0 || rect.height <= 0 || (rect.width === width && rect.height === height)) return;
    width = rect.width; height = rect.height;
    clearTimeout(timer);
    timer = setTimeout(() => {
      const network = getNetwork();
      network?.redraw(); network?.fit({ animation: false });
    }, 120);
  });
  observer.observe(element);
  return () => { clearTimeout(timer); observer.disconnect(); };
}
