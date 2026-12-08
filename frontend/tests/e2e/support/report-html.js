const STATUS_ORDER = ['Pass', 'Fail', 'Blocked', 'Not Executed', 'Deferred'];

const LABELS = {
  Pass: 'Passed',
  Fail: 'Failed',
  Blocked: 'Blocked',
  'Not Executed': 'Skipped (Manual)',
  Deferred: 'Deferred',
};

const COLORS = {
  Pass: '#1a7f37',
  Fail: '#cf222e',
  Blocked: '#9a6700',
  'Not Executed': '#57606a',
  Deferred: '#6e7781',
};

const BG_TINTS = {
  Pass: '#dafbe1',
  Fail: '#ffebe9',
  Blocked: '#fff8c5',
  'Not Executed': '#eaeef2',
  Deferred: '#eaeef2',
};

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
}

function formatDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return '—';
  const n = Number(ms);
  if (n < 1000) return `${Math.round(n)}ms`;
  const sec = n / 1000;
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return `${mins}m ${rem}s`;
}

function polarToCartesian(cx, cy, r, angleDeg) {
  const rad = ((angleDeg - 90) * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function donutArcPath(cx, cy, rOuter, rInner, startDeg, endDeg) {
  const sweep = endDeg - startDeg;
  if (sweep >= 359.99) {
    return [
      `M ${cx} ${cy - rOuter}`,
      `A ${rOuter} ${rOuter} 0 1 1 ${cx - 0.01} ${cy - rOuter} Z`,
      `M ${cx} ${cy - rInner}`,
      `A ${rInner} ${rInner} 0 1 0 ${cx - 0.01} ${cy - rInner} Z`,
    ].join(' ');
  }
  const p1 = polarToCartesian(cx, cy, rOuter, startDeg);
  const p2 = polarToCartesian(cx, cy, rOuter, endDeg);
  const p3 = polarToCartesian(cx, cy, rInner, endDeg);
  const p4 = polarToCartesian(cx, cy, rInner, startDeg);
  const large = sweep > 180 ? 1 : 0;
  return [
    `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`,
    `A ${rOuter} ${rOuter} 0 ${large} 1 ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    `L ${p3.x.toFixed(2)} ${p3.y.toFixed(2)}`,
    `A ${rInner} ${rInner} 0 ${large} 0 ${p4.x.toFixed(2)} ${p4.y.toFixed(2)}`,
    'Z',
  ].join(' ');
}

function renderDonutSvg(totals, totalCases) {
  const cx = 112;
  const cy = 112;
  const rOuter = 90;
  const rInner = 54;
  const executed = (totals.Pass || 0) + (totals.Fail || 0);
  const execPassRate = executed > 0 ? ((totals.Pass / executed) * 100).toFixed(1) : '0.0';
  const totalPassRate = totalCases > 0 ? (((totals.Pass || 0) / totalCases) * 100).toFixed(1) : '0.0';

  let cursor = 0;
  const segments = STATUS_ORDER
    .map(status => ({ status, count: totals[status] || 0 }))
    .filter(item => item.count > 0);

  const paths = totalCases > 0 ? segments.map(({ status, count }) => {
    const angle = (count / totalCases) * 360;
    const d = donutArcPath(cx, cy, rOuter, rInner, cursor, cursor + angle);
    cursor += angle;
    const pct = ((count / totalCases) * 100).toFixed(1);
    return `<path d="${d}" fill="${COLORS[status]}" fill-rule="evenodd"><title>${escapeHtml(LABELS[status])}: ${count} (${pct}%)</title></path>`;
  }).join('') : `<circle cx="${cx}" cy="${cy}" r="${(rOuter + rInner) / 2}" fill="none" stroke="#d0d7de" stroke-width="${rOuter - rInner}" />`;

  const legend = STATUS_ORDER
    .map(status => ({ status, count: totals[status] || 0 }))
    .filter(item => item.count > 0 || item.status !== 'Deferred')
    .map(({ status, count }, idx) => {
      const pct = totalCases > 0 ? ((count / totalCases) * 100).toFixed(1) : '0.0';
      const y = 42 + idx * 36;
      return `
        <g transform="translate(238, ${y})">
          <rect x="0" y="-11" width="13" height="13" rx="3" fill="${COLORS[status]}" />
          <text x="20" y="0" font-size="13" fill="#24292f" font-weight="600">${escapeHtml(LABELS[status])}</text>
          <text x="20" y="15" font-size="12" fill="#57606a">${count} tests (${pct}%)</text>
        </g>`;
    }).join('');

  return `<svg viewBox="0 0 430 226" width="100%" height="226" role="img" aria-label="Test Outcome Distribution Chart">
    ${paths}
    <text x="${cx}" y="${cy - 5}" text-anchor="middle" font-size="22" font-weight="700" fill="#24292f">${execPassRate}%</text>
    <text x="${cx}" y="${cy + 13}" text-anchor="middle" font-size="11" fill="#57606a">Pass rate (executed)</text>
    <text x="${cx}" y="${cy + 27}" text-anchor="middle" font-size="10.5" fill="#6e7781">${totalPassRate}% of total</text>
    ${legend}
  </svg>`;
}

function renderSprintBarSvg(rows) {
  const sprints = [1, 2, 3, 4, 5, 6].map(sprint => {
    const sub = rows.filter(r => r.sprint === sprint);
    return {
      sprint,
      total: sub.length,
      counts: Object.fromEntries(STATUS_ORDER.map(st => [st, sub.filter(r => r.status === st).length])),
    };
  });
  const maxTotal = Math.max(1, ...sprints.map(s => s.total));
  const chartTop = 24;
  const chartHeight = 160;
  const baseLine = chartTop + chartHeight;
  const stackOrder = ['Pass', 'Fail', 'Blocked', 'Not Executed', 'Deferred'];

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map(ratio => {
    const val = Math.round(maxTotal * ratio);
    const y = baseLine - ratio * chartHeight;
    return `
      <line x1="42" y1="${y.toFixed(1)}" x2="548" y2="${y.toFixed(1)}" stroke="#d8dee4" stroke-dasharray="${ratio === 0 ? 'none' : '3,3'}" />
      <text x="36" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#57606a">${val}</text>`;
  }).join('');

  const bars = sprints.map((item, index) => {
    const x = 62 + index * 80;
    const width = 46;
    let yBottom = baseLine;
    const rects = stackOrder.map(st => {
      const c = item.counts[st] || 0;
      if (c <= 0) return '';
      const h = (c / maxTotal) * chartHeight;
      yBottom -= h;
      return `<rect x="${x}" y="${yBottom.toFixed(2)}" width="${width}" height="${Math.max(1.5, h).toFixed(2)}" fill="${COLORS[st]}"><title>Sprint ${item.sprint} · ${escapeHtml(LABELS[st])}: ${c}</title></rect>`;
    }).join('');
    const totalH = (item.total / maxTotal) * chartHeight;
    const labelY = baseLine - totalH - 6;
    const p = item.counts.Pass || 0;
    const f = item.counts.Fail || 0;
    return `
      ${rects}
      <text x="${x + width / 2}" y="${Math.max(14, labelY).toFixed(1)}" text-anchor="middle" font-size="12" font-weight="700" fill="#24292f">${item.total}</text>
      <text x="${x + width / 2}" y="${baseLine + 17}" text-anchor="middle" font-size="12" font-weight="600" fill="#24292f">Sprint ${item.sprint}</text>
      <text x="${x + width / 2}" y="${baseLine + 32}" text-anchor="middle" font-size="10.5" fill="#57606a">${p}P / ${f}F</text>`;
  }).join('');

  return `<svg viewBox="0 0 564 228" width="100%" height="228" role="img" aria-label="Results by Sprint Chart">
    ${yTicks}
    ${bars}
  </svg>`;
}

function renderCoverageBarSvg(automation, totalCases) {
  const segments = [
    { key: 'automatic', label: 'Automated', color: '#0969da' },
    { key: 'manual', label: 'Manual', color: '#57606a' },
    { key: 'blocked', label: 'Blocked', color: '#9a6700' },
    { key: 'partial', label: 'Partial', color: '#bf8700' },
    { key: 'pending', label: 'Pending', color: '#cf222e' },
  ].map(s => ({ ...s, count: automation[s.key] || 0 })).filter(s => s.count > 0);

  let xCursor = 12;
  const barWidth = 936;
  const rects = segments.map(seg => {
    const w = totalCases > 0 ? (seg.count / totalCases) * barWidth : 0;
    const pct = totalCases > 0 ? ((seg.count / totalCases) * 100).toFixed(1) : '0.0';
    const piece = `<rect x="${xCursor.toFixed(1)}" y="12" width="${w.toFixed(1)}" height="22" fill="${seg.color}"><title>${escapeHtml(seg.label)}: ${seg.count} (${pct}%)</title></rect>`;
    const textLabel = w > 54 ? `<text x="${(xCursor + w / 2).toFixed(1)}" y="27" text-anchor="middle" font-size="11" font-weight="700" fill="#ffffff">${seg.count} (${pct}%)</text>` : '';
    xCursor += w;
    return piece + textLabel;
  }).join('');

  const legend = segments.map((seg, i) => {
    const lx = 12 + i * 210;
    const pct = totalCases > 0 ? ((seg.count / totalCases) * 100).toFixed(1) : '0.0';
    return `<g transform="translate(${lx}, 54)">
      <rect x="0" y="-10" width="12" height="12" rx="2" fill="${seg.color}" />
      <text x="18" y="0" font-size="12" fill="#24292f">${escapeHtml(seg.label)}: <strong>${seg.count}</strong> (${pct}%)</text>
    </g>`;
  }).join('');

  return `<svg viewBox="0 0 960 68" width="100%" height="68" role="img" aria-label="Automation Coverage Chart">
    <rect x="12" y="12" width="${barWidth}" height="22" rx="6" fill="#eaeef2" />
    ${rects}
    ${legend}
  </svg>`;
}

function statusIcon(status) {
  if (status === 'Pass') return '<span class="pw-icon pw-icon-pass" title="Passed">&#10003;</span>';
  if (status === 'Fail') return '<span class="pw-icon pw-icon-fail" title="Failed">&#10005;</span>';
  if (status === 'Blocked') return '<span class="pw-icon pw-icon-blocked" title="Blocked">&#8856;</span>';
  return '<span class="pw-icon pw-icon-skip" title="Skipped">&#9675;</span>';
}

function attachmentLabel(path) {
  if (path.endsWith('.png')) return 'Screenshot';
  if (path.endsWith('.json')) return 'Pytest JSON';
  if (path.endsWith('.zip')) return 'Playwright Trace';
  return 'Attachment';
}

export function renderReportHtml({ summary, rows }) {
  const totals = summary.totals || {};
  const automation = summary.automation || {};
  const totalCases = rows.length || summary.selectedCases || 670;
  const executed = (totals.Pass || 0) + (totals.Fail || 0);
  const execPassRate = executed > 0 ? ((totals.Pass / executed) * 100).toFixed(1) : '0.0';
  const totalDurationMs = summary.startedAt && summary.endedAt
    ? Math.max(0, new Date(summary.endedAt) - new Date(summary.startedAt))
    : null;

  const sprintSummaryRows = [1, 2, 3, 4, 5, 6].map(sprint => {
    const sub = rows.filter(r => r.sprint === sprint);
    const p = sub.filter(r => r.status === 'Pass').length;
    const f = sub.filter(r => r.status === 'Fail').length;
    const b = sub.filter(r => r.status === 'Blocked').length;
    const s = sub.filter(r => r.status === 'Not Executed' || r.status === 'Deferred').length;
    const rate = p + f > 0 ? ((p / (p + f)) * 100).toFixed(1) + '%' : '—';
    const specFile = `tests/e2e/sprint-0${sprint}/cases.spec.js`;
    return `<tr>
      <td><code>${specFile}</code></td>
      <td>${sub.length}</td>
      <td style="color:${COLORS.Pass};font-weight:600">${p}</td>
      <td style="color:${f ? COLORS.Fail : '#57606a'};font-weight:${f ? 700 : 400}">${f}</td>
      <td style="color:${b ? COLORS.Blocked : '#57606a'};font-weight:${b ? 600 : 400}">${b}</td>
      <td>${s}</td>
      <td><strong>${rate}</strong></td>
    </tr>`;
  }).join('');

  const specSections = [1, 2, 3, 4, 5, 6].map(sprint => {
    const sub = rows.filter(r => r.sprint === sprint);
    const p = sub.filter(r => r.status === 'Pass').length;
    const f = sub.filter(r => r.status === 'Fail').length;
    const b = sub.filter(r => r.status === 'Blocked').length;
    const s = sub.filter(r => r.status === 'Not Executed' || r.status === 'Deferred').length;
    const specFile = `tests/e2e/sprint-0${sprint}/cases.spec.js`;
    const tag = `@sprint-0${sprint}`;

    const items = sub.map(row => {
      const openAttr = row.status === 'Fail' ? ' open' : '';
      const attachmentsHtml = (row.evidence || []).length
        ? (row.evidence || []).map(path =>
            `<a class="pw-attach-chip" href="${escapeHtml(path)}" target="_blank" rel="noreferrer">${escapeHtml(attachmentLabel(path))}: <code>${escapeHtml(path.split('/').at(-1))}</code></a>`
          ).join(' ')
        : '<span class="pw-muted">None</span>';
      const actualBoxClass = row.status === 'Fail' ? 'pw-box pw-box-error' : 'pw-box';
      const actualLabel = row.status === 'Fail' ? 'Error / Actual Result' : 'Actual Result';

      return `<details class="pw-test" data-sprint="${row.sprint}" data-status="${escapeHtml(row.status)}" data-text="${escapeHtml((row.id + ' ' + row.title + ' ' + row.actual + ' ' + row.expected).toLowerCase())}"${openAttr}>
        <summary class="pw-test-summary">
          <span class="pw-test-left">
            ${statusIcon(row.status)}
            <span class="pw-test-id">[${escapeHtml(row.id)}]</span>
            <span class="pw-test-title">${escapeHtml(row.title)}</span>
            <span class="pw-tag">${tag}</span>
            <span class="pw-mode">${escapeHtml(row.mode)}</span>
          </span>
          <span class="pw-test-right">
            <span class="pw-pill" style="background:${BG_TINTS[row.status] || '#eaeef2'};color:${COLORS[row.status] || '#57606a'}">${escapeHtml(LABELS[row.status] || row.status)}</span>
            <span class="pw-duration">${escapeHtml(formatDuration(row.durationMs))}</span>
          </span>
        </summary>
        <div class="pw-test-body">
          <div class="${actualBoxClass}">
            <div class="pw-box-title">${actualLabel}</div>
            <pre class="pw-pre">${escapeHtml(row.actual)}</pre>
          </div>
          <div class="pw-box">
            <div class="pw-box-title">Expected Result</div>
            <div class="pw-text">${escapeHtml(row.expected)}</div>
          </div>
          <div class="pw-attach-row">
            <span class="pw-box-title" style="margin:0 8px 0 0">Attachments:</span>
            ${attachmentsHtml}
          </div>
        </div>
      </details>`;
    }).join('');

    return `<section class="pw-file-card" data-file-sprint="${sprint}">
      <header class="pw-file-header">
        <div class="pw-file-name">
          <span class="pw-file-badge">Sprint ${sprint}</span>
          <code>${specFile}</code>
        </div>
        <div class="pw-file-stats">
          <span class="pw-stat pw-stat-pass">&#10003; ${p}</span>
          <span class="pw-stat pw-stat-fail">&#10005; ${f}</span>
          <span class="pw-stat pw-stat-blocked">&#8856; ${b}</span>
          <span class="pw-stat pw-stat-skip">&#9675; ${s}</span>
        </div>
      </header>
      <div class="pw-test-list">${items}</div>
    </section>`;
  }).join('');

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Playwright Test Report — FinMind (${escapeHtml(summary.runId)})</title>
<style>
  :root {
    --color-canvas-default: #ffffff;
    --color-canvas-subtle: #f6f8fa;
    --color-border-default: #d0d7de;
    --color-border-muted: #d8dee4;
    --color-fg-default: #24292f;
    --color-fg-muted: #57606a;
    --color-accent-fg: #0969da;
    --color-success-fg: #1a7f37;
    --color-danger-fg: #cf222e;
    --color-attention-fg: #9a6700;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    color: var(--color-fg-default);
    background: var(--color-canvas-subtle);
  }
  .pw-shell {
    max-width: 1120px;
    margin: 0 auto;
    padding: 20px 16px 48px;
  }
  .pw-header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-start;
    gap: 16px;
    margin-bottom: 16px;
    padding: 16px 20px;
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
  }
  .pw-brand {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 0 0 6px;
    font-size: 20px;
    font-weight: 700;
  }
  .pw-logo {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 34px;
    height: 34px;
    flex-shrink: 0;
  }
  .pw-meta {
    margin: 0;
    font-size: 12.5px;
    color: var(--color-fg-muted);
  }
  .pw-meta code {
    padding: 1px 5px;
    border-radius: 4px;
    background: var(--color-canvas-subtle);
    border: 1px solid var(--color-border-muted);
    font-size: 12px;
  }
  .pw-actions-top {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .pw-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--color-fg-default);
    background: var(--color-canvas-subtle);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
    cursor: pointer;
    text-decoration: none;
  }
  .pw-btn:hover { background: #eef1f4; }
  .pw-btn-primary {
    color: #ffffff;
    background: #1f883d;
    border-color: #1a7f37;
  }
  .pw-btn-primary:hover { background: #1a7f37; }
  .pw-toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 16px;
    padding: 12px 14px;
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
  }
  .pw-search-wrap {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    flex: 1 1 320px;
  }
  .pw-input, .pw-select {
    padding: 5px 10px;
    font-size: 13px;
    color: var(--color-fg-default);
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
  }
  .pw-input { min-width: 230px; flex: 1 1 220px; }
  .pw-filter-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }
  .pw-filter-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--color-fg-muted);
    background: var(--color-canvas-subtle);
    border: 1px solid var(--color-border-default);
    border-radius: 20px;
    cursor: pointer;
  }
  .pw-filter-pill.active {
    color: #ffffff;
    background: #0969da;
    border-color: #0969da;
  }
  .pw-filter-pill .count {
    padding: 0 6px;
    border-radius: 10px;
    background: rgba(27, 31, 36, 0.08);
    font-size: 11px;
  }
  .pw-filter-pill.active .count { background: rgba(255, 255, 255, 0.25); color: #fff; }
  .pw-kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 12px;
    margin-bottom: 16px;
  }
  .pw-kpi {
    padding: 12px 14px;
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
  }
  .pw-kpi-label { font-size: 11.5px; font-weight: 600; color: var(--color-fg-muted); text-transform: uppercase; letter-spacing: .04em; }
  .pw-kpi-value { font-size: 24px; font-weight: 700; margin-top: 2px; }
  .pw-kpi-sub { font-size: 12px; color: var(--color-fg-muted); }
  .pw-charts-grid {
    display: grid;
    grid-template-columns: minmax(320px, 1fr) minmax(420px, 1.35fr);
    gap: 14px;
    margin-bottom: 14px;
  }
  @media (max-width: 920px) { .pw-charts-grid { grid-template-columns: 1fr; } }
  .pw-card {
    padding: 14px 16px;
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
    margin-bottom: 14px;
  }
  .pw-card h2 {
    margin: 0 0 10px;
    font-size: 14px;
    font-weight: 600;
    color: var(--color-fg-default);
    border-bottom: 1px solid var(--color-border-muted);
    padding-bottom: 6px;
  }
  .pw-summary-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  .pw-summary-table th, .pw-summary-table td {
    padding: 7px 10px;
    border-bottom: 1px solid var(--color-border-muted);
    text-align: left;
  }
  .pw-summary-table thead th {
    font-size: 12px;
    font-weight: 600;
    color: var(--color-fg-muted);
    background: var(--color-canvas-subtle);
  }
  .pw-section-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin: 18px 0 10px;
  }
  .pw-section-head h2 { margin: 0; font-size: 15px; font-weight: 600; }
  .pw-file-card {
    margin-bottom: 14px;
    background: var(--color-canvas-default);
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
    overflow: hidden;
  }
  .pw-file-header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    padding: 9px 14px;
    background: var(--color-canvas-subtle);
    border-bottom: 1px solid var(--color-border-default);
  }
  .pw-file-name { display: flex; align-items: center; gap: 8px; font-weight: 600; font-size: 13px; }
  .pw-file-badge {
    padding: 2px 8px;
    border-radius: 12px;
    background: #ddf4ff;
    color: #0969da;
    font-size: 11.5px;
    font-weight: 700;
  }
  .pw-file-stats { display: flex; gap: 10px; font-size: 12px; font-weight: 600; }
  .pw-stat-pass { color: var(--color-success-fg); }
  .pw-stat-fail { color: var(--color-danger-fg); }
  .pw-stat-blocked { color: var(--color-attention-fg); }
  .pw-stat-skip { color: var(--color-fg-muted); }
  .pw-test { border-bottom: 1px solid var(--color-border-muted); }
  .pw-test:last-child { border-bottom: none; }
  .pw-test-summary {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 14px;
    cursor: pointer;
    list-style: none;
  }
  .pw-test-summary::-webkit-details-marker { display: none; }
  .pw-test-summary:hover { background: #f6f8fa; }
  .pw-test-left { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; min-width: 0; }
  .pw-test-right { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
  .pw-icon { font-weight: 700; font-size: 13px; width: 16px; text-align: center; }
  .pw-icon-pass { color: var(--color-success-fg); }
  .pw-icon-fail { color: var(--color-danger-fg); }
  .pw-icon-blocked { color: var(--color-attention-fg); }
  .pw-icon-skip { color: var(--color-fg-muted); }
  .pw-test-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; font-weight: 700; color: var(--color-fg-default); }
  .pw-test-title { font-size: 13px; color: var(--color-fg-default); }
  .pw-tag {
    padding: 1px 7px;
    border-radius: 12px;
    background: #eaeef2;
    color: #0969da;
    font-size: 11px;
    font-weight: 600;
  }
  .pw-mode {
    padding: 1px 6px;
    border-radius: 4px;
    border: 1px solid var(--color-border-muted);
    color: var(--color-fg-muted);
    font-size: 11px;
  }
  .pw-pill {
    padding: 2px 8px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 600;
  }
  .pw-duration { font-size: 12px; color: var(--color-fg-muted); min-width: 46px; text-align: right; font-variant-numeric: tabular-nums; }
  .pw-test-body {
    padding: 10px 16px 14px 36px;
    background: #fcfcfd;
    border-top: 1px solid var(--color-border-muted);
    display: grid;
    gap: 8px;
  }
  .pw-box {
    padding: 8px 10px;
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
    background: #ffffff;
  }
  .pw-box-error {
    border-color: #ff8182;
    background: #fff8f8;
  }
  .pw-box-title {
    font-size: 11.5px;
    font-weight: 700;
    color: var(--color-fg-muted);
    margin-bottom: 4px;
    text-transform: uppercase;
    letter-spacing: .03em;
  }
  .pw-box-error .pw-box-title { color: var(--color-danger-fg); }
  .pw-pre {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font: 12px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace;
    color: var(--color-fg-default);
  }
  .pw-text { font-size: 12.5px; color: var(--color-fg-default); }
  .pw-attach-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
  .pw-attach-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border: 1px solid var(--color-border-default);
    border-radius: 6px;
    background: #ffffff;
    color: var(--color-accent-fg);
    text-decoration: none;
    font-size: 11.5px;
  }
  .pw-attach-chip:hover { text-decoration: underline; }
  .pw-muted { color: var(--color-fg-muted); font-size: 12px; }
  @media print {
    body { background: #fff; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    .pw-shell { max-width: none; padding: 0; }
    .no-print { display: none !important; }
    .pw-kpi, .pw-card, .pw-file-header, .pw-test { break-inside: avoid; }
  }
</style>
</head>
<body>
<div class="pw-shell">
  <header class="pw-header">
    <div>
      <h1 class="pw-brand"><span class="pw-logo" aria-hidden="true"><svg viewBox="0 0 64 64" width="32" height="32" role="img" aria-label="Playwright"><path d="M9.5 14.5C15.5 11.5 23 11 29.5 14.2L27.2 38.6C24.5 41.8 18.8 43.2 14.2 40.5C9.2 37.6 6.8 30.8 7.5 21.8C7.8 18 8.3 15.1 9.5 14.5Z" fill="#D65348"/><ellipse cx="14.6" cy="24.2" rx="2.7" ry="1.9" transform="rotate(-12 14.6 24.2)" fill="#FFFFFF"/><ellipse cx="22.8" cy="23.4" rx="2.7" ry="1.9" transform="rotate(-8 22.8 23.4)" fill="#FFFFFF"/><path d="M13.5 31.2C16.2 34.4 20.6 34.8 23.8 32.1" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" fill="none"/><path d="M27.6 20.2C36.5 16.5 47.4 17.6 55.2 22.8C56.8 34.5 52.8 47.2 43.5 52.1C34.2 57 23.4 51.8 20.4 40.2C18.8 34 21.8 22.6 27.6 20.2Z" fill="#2EAD33"/><path d="M40.8 18.2C46.5 18.5 51.8 20.4 55.2 22.8C56.8 34.5 52.8 47.2 43.5 52.1C40.5 53.7 37.2 54.2 34.2 53.7C41.8 48.2 44.2 33.4 40.8 18.2Z" fill="#1F8A24" opacity="0.35"/><path d="M28.2 30.5C29.8 28.4 33 28.6 34.4 30.8" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" fill="none"/><path d="M42.2 31.2C44 29.2 47.2 29.6 48.4 31.9" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" fill="none"/><path d="M30 39.2C33.4 44.8 42.4 45.4 46.6 39.8L30 39.2Z" fill="#FFFFFF"/></svg></span> Playwright Test Report &mdash; FinMind (6 Sprints &middot; ${totalCases} Cases)</h1>
      <p class="pw-meta">
        Run ID: <code>${escapeHtml(summary.runId)}</code> ·
        Branch: <code>${escapeHtml(summary.branch || '—')}</code> ·
        Commit: <code>${escapeHtml((summary.commit || '').slice(0, 8))}</code> ·
        Playwright: <code>v${escapeHtml(summary.playwright || '—')}</code> ·
        Duration: <strong>${escapeHtml(formatDuration(totalDurationMs))}</strong>
      </p>
      <p class="pw-meta" style="margin-top:4px">
        Catalog Coverage: <strong>${automation.automatic || 0}</strong> automated ·
        <strong>${automation.manual || 0}</strong> manual ·
        <strong>${automation.blocked || 0}</strong> blocked ·
        <strong>${(automation.pending || 0) + (automation.partial || 0)}</strong> unmapped
      </p>
    </div>
    <div class="pw-actions-top no-print">
      <button type="button" class="pw-btn pw-btn-primary" onclick="window.print()">Print / Save as PDF</button>
      <a class="pw-btn" href="results.csv" download>Download CSV</a>
      <a class="pw-btn" href="results.json" download>Download JSON</a>
    </div>
  </header>

  <div class="pw-kpi-grid">
    <div class="pw-kpi"><div class="pw-kpi-label">Total Test Cases</div><div class="pw-kpi-value">${totalCases}</div><div class="pw-kpi-sub">Sprint 1 &ndash; Sprint 6</div></div>
    <div class="pw-kpi"><div class="pw-kpi-label">Passed</div><div class="pw-kpi-value" style="color:${COLORS.Pass}">${totals.Pass || 0}</div><div class="pw-kpi-sub">${execPassRate}% of ${executed} executed</div></div>
    <div class="pw-kpi"><div class="pw-kpi-label">Failed</div><div class="pw-kpi-value" style="color:${COLORS.Fail}">${totals.Fail || 0}</div><div class="pw-kpi-sub">Confirmed product defects</div></div>
    <div class="pw-kpi"><div class="pw-kpi-label">Blocked</div><div class="pw-kpi-value" style="color:${COLORS.Blocked}">${totals.Blocked || 0}</div><div class="pw-kpi-sub">Infra / Live LLM / NFR02</div></div>
    <div class="pw-kpi"><div class="pw-kpi-label">Skipped (Manual)</div><div class="pw-kpi-value" style="color:${COLORS['Not Executed']}">${totals['Not Executed'] || 0}</div><div class="pw-kpi-sub">Human study / Google OAuth</div></div>
  </div>

  <div class="pw-charts-grid">
    <section class="pw-card">
      <h2>Test Outcome Distribution</h2>
      ${renderDonutSvg(totals, totalCases)}
    </section>
    <section class="pw-card">
      <h2>Results by Sprint (Sprint 1 &ndash; Sprint 6)</h2>
      ${renderSprintBarSvg(rows)}
    </section>
  </div>

  <section class="pw-card">
    <h2>Automation Coverage</h2>
    ${renderCoverageBarSvg(automation, totalCases)}
  </section>

  <section class="pw-card">
    <h2>Summary by Spec File</h2>
    <table class="pw-summary-table">
      <thead>
        <tr><th>Spec File</th><th>Total</th><th>Passed</th><th>Failed</th><th>Blocked</th><th>Skipped (Manual)</th><th>Pass Rate</th></tr>
      </thead>
      <tbody>${sprintSummaryRows}</tbody>
    </table>
  </section>

  <div class="pw-toolbar no-print">
    <div class="pw-search-wrap">
      <input id="filter-query" class="pw-input" type="search" placeholder="Filter by test ID, title, or result...">
      <select id="filter-sprint" class="pw-select">
        <option value="all">All Sprints (${totalCases})</option>
        ${[1, 2, 3, 4, 5, 6].map(s => `<option value="${s}">Sprint ${s}</option>`).join('')}
      </select>
    </div>
    <div class="pw-filter-pills" id="status-pills">
      <button type="button" class="pw-filter-pill active" data-status="all">All <span class="count">${totalCases}</span></button>
      <button type="button" class="pw-filter-pill" data-status="Pass">Passed <span class="count">${totals.Pass || 0}</span></button>
      <button type="button" class="pw-filter-pill" data-status="Fail">Failed <span class="count">${totals.Fail || 0}</span></button>
      <button type="button" class="pw-filter-pill" data-status="Blocked">Blocked <span class="count">${totals.Blocked || 0}</span></button>
      <button type="button" class="pw-filter-pill" data-status="Not Executed">Skipped <span class="count">${totals['Not Executed'] || 0}</span></button>
    </div>
    <button type="button" id="toggle-all-btn" class="pw-btn">Expand All</button>
  </div>

  <div class="pw-section-head">
    <h2>Test Cases by Sprint</h2>
    <span id="filter-count" class="pw-muted">Showing ${rows.length} / ${rows.length} tests</span>
  </div>

  <div id="spec-groups">
    ${specSections}
  </div>
</div>

<script>
(function () {
  var queryEl = document.getElementById('filter-query');
  var sprintEl = document.getElementById('filter-sprint');
  var countEl = document.getElementById('filter-count');
  var pills = Array.from(document.querySelectorAll('#status-pills .pw-filter-pill'));
  var tests = Array.from(document.querySelectorAll('.pw-test'));
  var fileCards = Array.from(document.querySelectorAll('.pw-file-card'));
  var toggleBtn = document.getElementById('toggle-all-btn');
  var activeStatus = 'all';
  var allExpanded = false;

  function apply() {
    var sprintVal = sprintEl.value;
    var q = queryEl.value.trim().toLowerCase();
    var shown = 0;

    for (var i = 0; i < tests.length; i++) {
      var el = tests[i];
      var match = (sprintVal === 'all' || el.dataset.sprint === sprintVal) &&
                  (activeStatus === 'all' || el.dataset.status === activeStatus) &&
                  (!q || el.dataset.text.indexOf(q) !== -1);
      el.style.display = match ? '' : 'none';
      if (match) shown++;
    }

    for (var j = 0; j < fileCards.length; j++) {
      var card = fileCards[j];
      var visibleChildren = card.querySelectorAll('.pw-test:not([style*="display: none"])').length;
      card.style.display = visibleChildren > 0 ? '' : 'none';
    }

    countEl.textContent = 'Showing ' + shown + ' / ' + tests.length + ' tests';
  }

  for (var k = 0; k < pills.length; k++) {
    pills[k].addEventListener('click', function () {
      activeStatus = this.dataset.status;
      for (var m = 0; m < pills.length; m++) {
        pills[m].classList.toggle('active', pills[m] === this);
      }
      apply();
    });
  }

  sprintEl.addEventListener('change', apply);
  queryEl.addEventListener('input', apply);

  toggleBtn.addEventListener('click', function () {
    allExpanded = !allExpanded;
    for (var i = 0; i < tests.length; i++) {
      tests[i].open = allExpanded;
    }
    toggleBtn.textContent = allExpanded ? 'Collapse All' : 'Expand All';
  });
})();
</script>
</body>
</html>`;
}
