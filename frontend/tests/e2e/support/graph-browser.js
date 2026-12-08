import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const readyVersionId = 'gv-20261120-prod';

const versionsPayload = {
  versions: [{
    graph_version_id: readyVersionId,
    status: 'READY',
    corpus_id: 'corpus-prod-1',
    index_version_id: 'idx-prod-1',
    created_at: '2026-11-20T01:00:00Z',
    label: 'Phiên bản Graph chính thức',
  }],
};

const graphFixture = {
  meta: {
    graph_version_id: readyVersionId,
    status: 'READY',
    root_id: 'company:FPT',
    hops: 2,
    limit: 50,
    truncated: false,
    corpus_id: 'corpus-prod-1',
    index_version_id: 'idx-prod-1',
    filters: { relation_type: [], from: null, to: null },
  },
  nodes: [
    { id: 'company:FPT', type: 'Company', label: 'FPT', ticker: 'FPT' },
    { id: 'company:B', type: 'Company', label: 'Công ty B' },
    { id: 'company:C', type: 'Company', label: 'Công ty C' },
  ],
  edges: [
    {
      id: 'rel-ab',
      type: 'COOPERATES_WITH',
      source: 'company:FPT',
      target: 'company:B',
      temporal: { as_of: '2024-06-01', valid_from: null, valid_to: null },
      attributes: { cooperation_scope: 'AI Cloud' },
      review: { status: 'APPROVED', reviewer: 'qa', reviewed_at: '2024-06-02T00:00:00Z' },
      evidence_count: 1,
    },
    {
      id: 'rel-bc',
      type: 'COOPERATES_WITH',
      source: 'company:B',
      target: 'company:C',
      temporal: { as_of: '2024-07-01', valid_from: null, valid_to: null },
      attributes: { cooperation_scope: 'Hardware' },
      review: { status: 'APPROVED', reviewer: 'qa', reviewed_at: '2024-07-02T00:00:00Z' },
      evidence_count: 1,
    },
  ],
};

function relationDetail(id, docType = 'NEWS', url = 'https://fireant.vn/bai-viet/fpt-hop-tac/9001') {
  const edge = graphFixture.edges.find(e => e.id === id) || graphFixture.edges[0];
  return {
    meta: { graph_version_id: readyVersionId, status: 'READY' },
    relation: {
      ...edge,
      source: graphFixture.nodes.find(n => n.id === edge.source),
      target: graphFixture.nodes.find(n => n.id === edge.target),
      extraction: { relation_id: edge.id, extractor: 'wbs09' },
    },
    evidence: [{
      document_id: 'doc-news-9001',
      document_version: 'v1',
      chunk_id: 'chunk-9001-p1',
      doc_type: docType,
      title: 'FPT ký hợp tác AI Cloud cùng Công ty B',
      quote: 'FPT và Công ty B ký thỏa thuận hợp tác triển khai AI Cloud năm 2024.',
      locator: { kind: 'news_paragraph', source_id: '9001', row_keys: ['p1'] },
      open: { status: 'AVAILABLE', kind: 'WEB_ARTICLE', url },
    }],
  };
}

function graphApiHandler({ mode = 'ok', unsafeUrl = false } = {}) {
  return async (route, url) => {
    const p = url.pathname;
    if (p === '/api/companies') {
      return route.fulfill({ json: { items: [{ ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ' }] } });
    }
    if (p === '/api/graph/versions') return route.fulfill({ json: versionsPayload });
    if (p === '/api/graph/entities') {
      return route.fulfill({ json: {
        meta: { graph_version_id: readyVersionId, status: 'READY' },
        items: mode === 'empty' ? [] : [{ id: 'company:FPT', type: 'Company', label: 'FPT', ticker: 'FPT', relation_count: 2 }],
        truncated: false,
      } });
    }
    if (p === '/api/graph/neighborhood') {
      if (mode === 'error') return route.fulfill({ status: 500, json: { detail: 'Graph API unavailable' } });
      if (mode === 'empty') {
        return route.fulfill({ json: {
          ...graphFixture,
          meta: { ...graphFixture.meta, hops: Number(url.searchParams.get('hops') || 2) },
          nodes: [graphFixture.nodes[0]],
          edges: [],
        } });
      }
      return route.fulfill({ json: {
        ...graphFixture,
        meta: { ...graphFixture.meta, hops: Number(url.searchParams.get('hops') || 2) },
      } });
    }
    if (p.startsWith('/api/graph/relations/')) {
      const rid = p.split('/').at(-1);
      const urlToUse = unsafeUrl ? 'javascript:alert(1)' : 'https://fireant.vn/bai-viet/fpt-hop-tac/9001';
      return route.fulfill({ json: relationDetail(rid, 'NEWS', urlToUse) });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function graphTwoHopsAndSafeUrls(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyVersionId}&entity_id=company:FPT&hops=2&relation_id=rel-ab`);
    await expect(page.getByRole('heading', { name: 'Bằng chứng từ tài liệu' })).toBeVisible();
    // Arbitrary javascript: URL must NOT render an active link
    await expect(page.getByRole('link', { name: 'Mở nguồn gốc' })).toHaveCount(0);
    await expect(page.getByRole('status').filter({ hasText: /Chưa có đường dẫn nguồn mở được/ })).toBeVisible();
    // Try hops=3 in URL -> rejected by validQuery guard
    await page.goto(origin + `/graph?graph_version_id=${readyVersionId}&entity_id=company:FPT&hops=3`);
    await expect(page.getByText(/Bộ lọc trong liên kết không hợp lệ/)).toBeVisible();
    return 'Chromium: graph giới hạn tối đa 2 hop (hops=3 bị chặn) và từ chối URL tùy ý không hợp lệ trong provenance.';
  }, graphApiHandler({ unsafeUrl: true }), { info });
}

export function graphEmptyAndErrorNoMock(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyVersionId}&entity_id=company:FPT`);
    await expect(page.getByRole('alert').first()).toBeVisible();
    await expect(page.getByText('Công ty B')).toHaveCount(0);
    return 'Chromium: khi Graph API trả HTTP 500 hiển thị trạng thái lỗi rõ ràng, không rơi về dữ liệu mock.';
  }, graphApiHandler({ mode: 'error' }), { info });
}

export function graphMobileDrawer(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyVersionId}&entity_id=company:FPT`);
    await expect(page.getByRole('button', { name: /Xem bằng chứng/ }).first()).toBeVisible();
    await page.getByRole('button', { name: /Xem bằng chứng/ }).first().click();
    const drawer = page.getByRole('dialog', { name: 'Bằng chứng từ tài liệu' });
    await expect(drawer).toBeVisible();
    await drawer.getByRole('button', { name: 'Đóng' }).click();
    await expect(drawer).toBeHidden();
    return 'Chromium 375×812: mở chế độ danh sách graph, mở drawer chứng cứ và đóng drawer trở về graph bình thường.';
  }, graphApiHandler(), { viewport: { width: 375, height: 812 }, info });
}

export function graphNewsEdgeEvidence(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + `/graph?graph_version_id=${readyVersionId}&entity_id=company:FPT&relation_id=rel-ab`);
    const drawer = page.getByRole('dialog', { name: 'Bằng chứng từ tài liệu' });
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole('link', { name: 'Mở nguồn gốc' })).toHaveAttribute('href', 'https://fireant.vn/bai-viet/fpt-hop-tac/9001');
    await expect(drawer.getByText(/Trang \d+/)).toHaveCount(0);
    return 'Chromium: mở bằng chứng thật của cạnh News hiển thị đúng URL FireAnt, trích dẫn và không tự dựng số trang PDF.';
  }, graphApiHandler(), { info });
}
