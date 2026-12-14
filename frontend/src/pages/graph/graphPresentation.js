export const relationNames = {
  HAS_SUBSIDIARY: 'Công ty con', HAS_ASSOCIATE: 'Công ty liên kết', OWNS_SHARES: 'Sở hữu cổ phần',
  COOPERATES_WITH: 'Hợp tác', HOLDS_ROLE: 'Giữ chức vụ', APPOINTS: 'Bổ nhiệm',
  DISMISSES: 'Miễn nhiệm', INVOLVES: 'Tham gia sự kiện', FORMER_ROLE: 'Từng giữ chức vụ',
  RESIGNS: 'Từ nhiệm', REQUESTS_RESIGNATION: 'Đề nghị từ nhiệm',
};
export const entityNames = { Company: 'Doanh nghiệp', Person: 'Nhân sự', Event: 'Sự kiện' };
const personnelTypes = new Set(['HOLDS_ROLE', 'FORMER_ROLE', 'RESIGNS', 'REQUESTS_RESIGNATION', 'APPOINTS', 'DISMISSES']);
export const isPersonnelRelation = edge => personnelTypes.has(edge.type);
const eventTypes = new Set(['INVOLVES', 'APPOINTS', 'DISMISSES', 'RESIGNS', 'REQUESTS_RESIGNATION']);
const companyTypes = new Set(['HAS_SUBSIDIARY', 'HAS_ASSOCIATE', 'COOPERATES_WITH', 'OWNS_SHARES']);
export const isEventRelation = edge => eventTypes.has(edge.type);

export function showsEntitySubtitle() {
  // Relationships always belong to connecting edges, never glued under entity names.
  return false;
}

export function relationTag(edge) {
  const position = edge.attributes?.position;
  if (edge.type === 'HOLDS_ROLE' && position) return position;
  if (edge.type === 'FORMER_ROLE' && position) return `Từng giữ: ${position}`;
  return isPersonnelRelation(edge) ? relationLabel(edge) : relationNames[edge.type] || edge.type;
}

export function relationLabel(edge) {
  const position = edge.attributes?.position;
  return position && isPersonnelRelation(edge)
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

export function connectedNodeIds(nodeId, edges) {
  const ids = new Set([nodeId]);
  for (const edge of edges) {
    if (edge.source === nodeId) ids.add(edge.target);
    if (edge.target === nodeId) ids.add(edge.source);
  }
  return ids;
}

export function compactLabel(value, width = 17, maxLines = 3) {
  const words = value.trim().split(/\s+/u);
  const lines = [];
  let line = "";
  for (const word of words) {
    if (word.length > width) {
      if (line) lines.push(line);
      line = "";
      for (let i = 0; i < word.length; i += width) lines.push(word.slice(i, i + width));
    } else if (line && line.length + word.length + 1 > width) {
      lines.push(line);
      line = word;
    } else {
      line = line ? line + " " + word : word;
    }
    if (lines.length >= maxLines) break;
  }
  if (line) lines.push(line);
  const visible = lines.slice(0, maxLines);
  if (lines.length > maxLines || visible.join("").replace(/\s/g, "").length < value.replace(/\s/g, "").length) {
    visible[maxLines - 1] = visible[maxLines - 1].slice(0, width - 1).trimEnd() + "…";
  }
  return visible.join("\n");
}

export function graphTooltip(text) {
  const element = document.createElement("div");
  element.className = "gg-tooltip";
  element.textContent = text;
  return element;
}

// One arrow per directed relationship. Keep every original edge for evidence and deep links.
export function bundleGraphEdges(edges) {
  const groups = new Map(), byId = new Map();
  for (const edge of edges) {
    const key = JSON.stringify(edge.ui ? [edge.id] : [edge.source, edge.target, edge.type,
      edge.personnelClaim || edge.attributes?.position]);
    const records = groups.get(key) || [];
    if (records[0]?.contextOnly && !edge.contextOnly) records.unshift(edge);
    else records.push(edge);
    groups.set(key, records);
    byId.set(edge.id, records);
  }
  return { drawn: [...groups.values()].map(records => records[0]), byId };
}

export function combineRelationDetails(details) {
  const excerpts = new Map();
  const sourceRelations = details.map(({meta, relation, evidence}) => {
    for (const item of evidence) {
      const chunk = item.locator?.reconstruction?.source_chunk_id || item.chunk_id;
      const key = JSON.stringify([item.document_id, item.document_version, chunk, item.quote]);
      const previous = excerpts.get(key);
      if (!previous || (previous.open?.status !== 'AVAILABLE' && item.open?.status === 'AVAILABLE')) {
        excerpts.set(key, item);
      }
    }
    return {graph_version_id:meta.graph_version_id, relation_id:relation.id,
      temporal:relation.temporal, review:relation.review, chunk_ids:evidence.map(item=>item.chunk_id)};
  });
  return {...details[0], evidence:[...excerpts.values()], sourceRelations};
}

export function groupGraphEdges(edges) {
  const groups = new Map(), byId = new Map();
  for (const edge of edges) {
    const key = JSON.stringify([edge.source, edge.target].sort());
    const group = groups.get(key) || [];
    group.push(edge.id);
    groups.set(key, group);
    byId.set(edge.id, group);
  }
  return byId;
}

export function graphEdgeCurve(edge, group) {
  if (group.length < 2) return false;
  const index = group.indexOf(edge.id);
  return { enabled: true, type: Boolean(index % 2) === (edge.source > edge.target) ? "curvedCW" : "curvedCCW",
    roundness: 0.15 + Math.floor(index / 2) * 0.12 };
}

export function settleGraphNodes(dataset, targets) {
  if (!targets.length || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return () => {};
  const start = performance.now();
  const place = offset => dataset.update(targets.map(node => ({ id: node.id, y: node.y + offset })));
  const tick = now => {
    const remaining = Math.max(0, 1 - (now - start) / 180);
    place(10 * remaining ** 3);
    frame = remaining ? requestAnimationFrame(tick) : null;
  };
  place(10);
  let frame = requestAnimationFrame(tick);
  return () => {
    if (frame === null) return;
    cancelAnimationFrame(frame);
    frame = null;
    place(0);
  };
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
