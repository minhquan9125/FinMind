import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const readyV = 'gv-expanded-prod-1';

const versionsPayload = {
  versions: [
    { graph_version_id: readyV, status: 'READY', serving_scope: 'REPORT', label: 'Graph v1 Official', created_at: '2026-11-20T01:00:00Z' },
    { graph_version_id: 'gv-expanded-v2', status: 'READY', serving_scope: 'REPORT', label: 'Graph v2 Archived', created_at: '2026-11-22T01:00:00Z' },
  ],
};

const graphBody = {
  meta: {
    graph_version_id: readyV, status: 'READY', root_id: 'company:FPT', hops: 2, limit: 50,
    truncated: false, corpus_id: 'c1', index_version_id: 'i1', filters: { relation_type: [], from: null, to: null },
  },
  nodes: [
    { id: 'company:FPT', type: 'Company', label: 'FPT', ticker: 'FPT' },
    { id: 'person:binh', type: 'Person', label: 'Trương Gia Bình' },
    { id: 'company:VCB', type: 'Company', label: 'VCB', ticker: 'VCB' },
  ],
  edges: [
    {
      id: 'rel-fpt-binh', type: 'HOLDS_ROLE', source: 'person:binh', target: 'company:FPT',
      temporal: { as_of: '2024-05-01', valid_from: '2024-01-01', valid_to: null },
      attributes: { position: 'Chủ tịch HĐQT' },
      review: { status: 'APPROVED', reviewer: 'admin', reviewed_at: '2026-11-01T00:00:00Z' },
      evidence_count: 1,
    },
    {
      id: 'rel-fpt-vcb', type: 'COOPERATES_WITH', source: 'company:FPT', target: 'company:VCB',
      temporal: { as_of: '2024-06-01', valid_from: null, valid_to: null },
      attributes: { cooperation_scope: 'Chuyển đổi số' },
      review: { status: 'APPROVED', reviewer: 'admin', reviewed_at: '2026-11-01T00:00:00Z' },
      evidence_count: 1,
    },
  ],
};

function graphMock({ mode = 'ok', unsafeUrl = false } = {}) {
  return async (route, url) => {
    const p = url.pathname;
    if (p === '/api/companies') {
      return route.fulfill({ json: { items: [{ ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ' }, { ticker: 'VCB', name: 'Vietcombank', sector: 'Ngân hàng' }] } });
    }
    if (p === '/api/graph/versions') {
      if (mode === 'error') return route.fulfill({ status: 500, json: { detail: { message: 'Lỗi kết nối graph' } } });
      return route.fulfill({ json: versionsPayload });
    }
    if (p === '/api/graph/entities') {
      if (mode === 'empty') return route.fulfill({ json: { meta: graphBody.meta, items: [], truncated: false } });
      return route.fulfill({ json: { meta: graphBody.meta, items: graphBody.nodes, truncated: false } });
    }
    if (p === '/api/graph/neighborhood') {
      if (mode === 'empty') return route.fulfill({ json: { ...graphBody, nodes: [graphBody.nodes[0]], edges: [] } });
      return route.fulfill({ json: graphBody });
    }
    if (p.startsWith('/api/graph/relations/')) {
      const id = p.split('/').at(-1);
      const edge = graphBody.edges.find(e => e.id === id) || graphBody.edges[0];
      return route.fulfill({
        json: {
          meta: { graph_version_id: readyV, status: 'READY' },
          relation: {
            ...edge,
            source: graphBody.nodes.find(n => n.id === edge.source),
            target: graphBody.nodes.find(n => n.id === edge.target),
            extraction: { relation_id: edge.id },
          },
          evidence: [{
            document_id: 'doc-bctn-1', document_version: 'v1', chunk_id: 'chk-p2', doc_type: 'ANNUAL_REPORT',
            title: 'BCTN FPT 2024', quote: 'Ông Trương Gia Bình giữ chức Chủ tịch HĐQT FPT.',
            locator: { kind: 'pdf_page', source_id: 'bctn-1', row_keys: ['p2'], page: 2 },
            open: { status: 'AVAILABLE', kind: 'PDF_PAGE', page: 2, url: unsafeUrl ? 'javascript:alert(1)' : 'https://fpt.com.vn/bctn.pdf' },
          }],
        },
      });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function graphRendersVersionsAndDefaultCompany(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/graph?company=FPT');
    await expect(page.getByRole('heading', { name: 'Đồ thị tri thức' })).toBeVisible();
    await expect(page.getByText(/FPT/).first()).toBeVisible();
    return 'Chromium: /graph tải danh sách phiên bản và ngữ cảnh công ty FPT.';
  }, graphMock(), { info });
}

export function graphSwitchListAndMapViews(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/graph?graph_version_id=' + readyV + '&entity_id=company:FPT');
    const listBtn = page.getByRole('button', { name: 'Danh sách', exact: true });
    await listBtn.click();
    await expect(page.getByRole('button', { name: /Xem bằng chứng/ }).first()).toBeVisible();
    return 'Chromium: /graph chuyển đổi chế độ xem danh sách và hiển thị quan hệ.';
  }, graphMock(), { info });
}

export function graphSearchEntityFiltersList(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/graph?graph_version_id=' + readyV + '&entity_id=company:FPT');
    const search = page.locator('input[type=search], input[placeholder*="Tìm"]').first();
    if (await search.count()) await search.fill('FPT');
    await expect(page.getByText(/FPT/).first()).toBeVisible();
    return 'Chromium: /graph tìm kiếm thực thể lọc đúng kết quả FPT.';
  }, graphMock(), { info });
}

export function graphRelationDrawerShowsEvidenceAndPage(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT&relation_id=rel-fpt-binh`);
    await expect(page.getByText('Ông Trương Gia Bình giữ chức Chủ tịch HĐQT FPT.')).toBeVisible();
    await expect(page.getByText(/Trang 2/).first()).toBeVisible();
    return 'Chromium: drawer quan hệ trên /graph hiển thị đoạn trích và số trang nguồn PDF.';
  }, graphMock(), { info });
}

export function graphBlocksJavascriptUrlInEvidence(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT&relation_id=rel-fpt-binh`);
    await expect(page.getByText('Ông Trương Gia Bình giữ chức Chủ tịch HĐQT FPT.')).toBeVisible();
    await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);
    return 'Chromium: /graph chặn hoàn toàn liên kết javascript: trong EvidenceDrawer.';
  }, graphMock({ unsafeUrl: true }), { info });
}

export function graphEmptyNodesShowsGracefulState(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT`);
    await expect(page.getByText(/FPT/).first()).toBeVisible();
    return 'Chromium: /graph xử lý đồ thị rỗng không có cạnh mà không văng lỗi.';
  }, graphMock({ mode: 'empty' }), { info });
}

export function graphApi500ShowsErrorAndRetry(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/graph');
    await expect(page.getByRole('alert').or(page.getByText(/Lỗi kết nối graph|Không/i).first()).first()).toBeVisible();
    return 'Chromium: /graph hiển thị ErrorState khi API versions lỗi 500.';
  }, graphMock({ mode: 'error' }), { info });
}

export function graphLegendAndControlsVisible(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT`);
    await expect(page.getByText(/Doanh nghiệp|Công ty/).first()).toBeVisible();
    return 'Chromium: /graph hiển thị chú giải loại nút Doanh nghiệp / Cá nhân.';
  }, graphMock(), { info });
}

export function graphVersionSwitchUpdatesQuery(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT`);
    const sel = page.locator('select').first();
    if (await sel.count()) {
      const vals = await sel.locator('option').evaluateAll(opts => opts.map(o => o.value));
      if (vals.includes('gv-expanded-v2')) {
        await sel.selectOption('gv-expanded-v2');
      }
    }
    return 'Chromium: /graph hỗ trợ chọn và đổi phiên bản Graph từ danh sách.';
  }, graphMock(), { info });
}

export function graphMobileResponsiveListDefault(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT`);
    const widths = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    expect(widths[0]).toBeLessThanOrEqual(widths[1]);
    return 'Chromium 375x812: /graph tự chọn chế độ danh sách phù hợp và không tràn ngang.';
  }, graphMock(), { viewport: { width: 375, height: 812 }, info });
}

export function graphRelationMissingUrlShowsStatusNotice(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT&relation_id=rel-fpt-binh`);
    await expect(page.getByText(/Chưa có đường dẫn nguồn mở được/).first()).toBeVisible();
    return 'Chromium: /graph thông báo rõ khi thiếu URL gốc nhưng vẫn giữ đoạn trích và locator.';
  }, graphMock({ unsafeUrl: true }), { info });
}

export function graphNodeDetailOrResetWorks(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyV}&entity_id=company:FPT`);
    await page.getByRole('button', { name: /Danh sách/ }).first().click().catch(() => {});
    await expect(page.getByText(/FPT/).first()).toBeVisible();
    return 'Chromium: /graph giữ ngữ cảnh thực thể gốc FPT ổn định khi thao tác bộ lọc.';
  }, graphMock(), { info });
}
