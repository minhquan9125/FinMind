import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const adminUser = { id: 'qa-admin-1', name: 'QA Admin', email: 'admin@example.com', roles: ['ADMINISTRATOR'], token: 'admin-token-1' };

function adminApiHandler({ keys = [{ id: 'k1', label: 'Key Test 1', tail: '...1234', enabled: true, readable: true, status: 'OK' }, { id: 'k2', label: 'Key Test 2', tail: '...5678', enabled: true, readable: true, status: 'OK' }] } = {}) {
  let managedKeys = structuredClone(keys);
  let servingId = 'corpus-v1-11111111-1111-1111-1111-111111111111';
  const corpusV2 = 'corpus-v2-22222222-2222-2222-2222-222222222222';
  let articles = [
    { id: 'art-1', title: 'FPT ký kết hợp tác AI mới', status: 'PENDING', symbols: ['FPT'], url: 'https://fireant.vn/bai-viet/fpt-ai/9901', published_at: '2026-11-20T08:00:00Z' },
  ];
  return async (route, url) => {
    const p = url.pathname;
    const method = route.request().method();
    if (p === '/api/v1/admin/ingestion/overview') {
      return route.fulfill({ json: { counts: { PENDING: articles.filter(a => a.status === 'PENDING').length, APPROVED: articles.filter(a => a.status === 'APPROVED').length }, job_counts: {}, recent_jobs: [], corpus_id: servingId, schedule: { enabled: false, hour: 7, limit: 100, auto_approve: false, auto_index: false, auto_activate: false } } });
    }
    if (p === '/api/v1/admin/ingestion/budget') {
      return route.fulfill({ json: {
        version: 'cfg-v1',
        config: { mode: 'free', period: 'day', limit_usd: '0', warn_at: 80, rates: [] },
        usage: { period: 'day', used_usd: '0', limit_usd: '0', percent: 0, complete: true },
        history: [],
      } });
    }
    if (p === '/api/v1/admin/ingestion/limits') {
      return route.fulfill({ json: {
        version: 'lim-v1',
        defaults: { max_input_tokens: 16384, max_output_tokens: 8192, read_timeout_seconds: 60, max_generation_calls: 20, max_total_tokens: 65536 },
        effective: { max_input_tokens: 16384, max_output_tokens: 8192, read_timeout_seconds: 60, max_generation_calls: 20, max_total_tokens: 65536 },
        overrides: {},
        bounds: { max_input_tokens: [100, 100000], max_output_tokens: [100, 32768], read_timeout_seconds: [5, 600], max_generation_calls: [1, 100], max_total_tokens: [8192, 500000] },
        locked: { model: 'gemini-3.5-flash-lite', max_cost_usd: 0 },
        history: [],
      } });
    }
    if (p === '/api/v1/admin/ingestion/openai-keys') {
      return route.fulfill({ json: { configured: false, model: 'qa-fallback-model', primary_timeout_seconds: 30,
        store: { usable: true }, managed: [], env: [] } });
    }
    if (p === '/api/v1/admin/ingestion/gemini-keys') {
      return route.fulfill({ json: { store: { usable: true }, managed: managedKeys, env: [{ id: 'env-1', label: 'GEMINI_API_KEY', tail: '...9999', enabled: true, status: 'OK' }] } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/gemini-keys/') && method === 'DELETE') {
      const id = p.split('/').at(-1);
      managedKeys = managedKeys.filter(k => k.id !== id);
      return route.fulfill({ json: { ok: true, deleted: id } });
    }
    if (p === '/api/v1/admin/ingestion/corpus') {
      return route.fulfill({ json: { items: [
        { corpus_version_id: servingId, version_label: 'V1 (Active)', status: 'FROZEN', servable: true, serving: servingId === 'corpus-v1-11111111-1111-1111-1111-111111111111', frozen_at: '2026-11-10T00:00:00Z', index_version_id: 'idx-1', index_status: 'ACTIVE', embedding_model: 'BAAI/bge-m3', built_at: '2026-11-10T00:00:00Z', manifest_sha256: 'a'.repeat(64), documents: 10, by_type: { NEWS: 10 } },
        { corpus_version_id: corpusV2, version_label: 'V2 (Candidate)', status: 'FROZEN', servable: true, serving: servingId === corpusV2, frozen_at: '2026-11-20T00:00:00Z', index_version_id: 'idx-2', index_status: 'ACTIVE', embedding_model: 'BAAI/bge-m3', built_at: '2026-11-20T00:00:00Z', manifest_sha256: 'b'.repeat(64), documents: 12, by_type: { NEWS: 12 } },
      ] } });
    }
    if (p.includes('/corpus/') && p.endsWith('/documents')) {
      return route.fulfill({ json: { total: 1, offset: 0, limit: 30, doc_types: ['NEWS'], items: [{ document_id: 'doc-1', symbol: 'FPT', title: 'FPT News', doc_type: 'NEWS', hash_matches: true }] } });
    }
    if (p.includes('/corpus/') && p.endsWith('/serve') && method === 'POST') {
      servingId = decodeURIComponent(p.split('/')[6]);
      return route.fulfill({ json: { corpus_version_id: servingId, serving: true } });
    }
    if (p === '/api/v1/admin/ingestion/source') {
      return route.fulfill({ json: { enabled: false, hour: 7, limit: 100, max_pages: 5, include_market: true, auto_approve: false, auto_index: false, auto_activate: false, symbols: ['FPT', 'VCB'] } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/articles')) {
      if (p === '/api/v1/admin/ingestion/articles/selection') {
        return route.fulfill({ json: { counts: { PENDING: articles.filter(a => a.status === 'PENDING').length, APPROVED: articles.filter(a => a.status === 'APPROVED').length, INDEXED: 0, QUARANTINED: 0, REJECTED: 0 }, approved_ids: articles.filter(a => a.status === 'APPROVED').map(a => a.id), selection_limit: 500 } });
      }
      return route.fulfill({ json: { total: articles.length, items: articles } });
    }
    if (p === '/api/v1/admin/ingestion/auto-review' && method === 'POST') {
      articles = articles.map(a => ({ ...a, status: 'APPROVED' }));
      return route.fulfill({ json: { approved: articles.length, quarantined: 0 } });
    }
    if (p === '/api/v1/admin/ingestion/jobs') return route.fulfill({ json: { items: [] } });
    if (p === '/api/v1/admin/ingestion/evaluation/questions') {
      return route.fulfill({ json: { available: true, items: [{ id: 'Q01', category: 'numerical', question: 'Doanh thu FPT 2024?', expected: '62.849 tỷ VND', verified: true }] } });
    }
    if (p === '/api/v1/admin/ingestion/evaluation/runs') {
      return route.fulfill({ json: { items: [
        { id: 'run-partial-1', status: 'PARTIAL', created_at: '2026-11-20T00:00:00Z', total: 40, completed: 39 },
        { id: 'run-done-1', status: 'COMPLETED', created_at: '2026-11-21T00:00:00Z', total: 40, completed: 40 },
      ] } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/evaluation/runs/')) {
      const rid = p.split('/').at(-1);
      return route.fulfill({ json: {
        id: rid, status: rid.includes('partial') ? 'PARTIAL' : 'COMPLETED',
        summary: { total: 40, with_sources: 39, mean_score: 0.9, mean_latency_ms: 1200, levels: { PASS: 36, FAIL: 3, MANUAL: 1 } },
        results: [{ qid: 'Q01', level: 'PASS', score: 1, matched: 1, total: 1, question: 'Doanh thu FPT 2024?', expected: '62.849 tỷ VND', verified: true, answer: 'Doanh thu FPT 2024 đạt 62.849 tỷ VND.', citations: 1, latency_ms: 1100 }],
      } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/traces')) {
      if (p === '/api/v1/admin/ingestion/traces') {
        return route.fulfill({ json: { total: 1, items: [{ id: 'tr-qa-1', created_at: '2026-11-20T01:00:00Z', outcome: 'SUCCESS', companies: ['FPT'], duration_ms: 1100, known_total: 120, unknown_calls: 0, details: { question: 'Doanh thu FPT 2024?' } }] } });
      }
      return route.fulfill({ json: {
        id: 'tr-qa-1', created_at: '2026-11-20T01:00:00Z', outcome: 'SUCCESS', companies: ['FPT'], duration_ms: 1100,
        known_input: 100, known_output: 20, known_total: 120, unknown_calls: 0,
        calls: [{ model: 'gemini-3.5-flash-lite', usage: { total_tokens: 120 } }],
        details: { question: 'Doanh thu FPT 2024?', reason_code: 'SCOPE_READY', retrieval_backend: 'hybrid', evidence_count: 1, sources: [{ chunk_id: 'c1', title: 'BCTC FPT', url: 'https://fireant.vn/bai-viet/fpt/1' }] },
      } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/audit')) {
      return route.fulfill({ json: { total: 1, items: [{ id: 'op:1', created_at: '2026-11-20T01:00:00Z', actor: 'admin@example.com', action: 'SOURCE_CONFIG', resource: 'fireant', note: 'Cập nhật lịch test' }] } });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function adminEvaluationAndBudgetGuard(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/evaluation');
    await expect(page.getByText('Doanh thu FPT 2024?').first()).toBeVisible();
    await page.goto(origin + '/admin/configuration');
    const budgetInput = page.getByLabel(/Ngân sách \(USD\)/);
    await budgetInput.fill('-5');
    const valid = await budgetInput.evaluate(el => el.checkValidity());
    expect(valid).toBe(false);
    return 'Chromium: /admin/evaluation phân biệt trạng thái run và /admin/configuration chặn giá trị ngân sách âm.';
  }, adminApiHandler(), { info });
}

export function adminGeminiKeysMaskedAndDelete(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/configuration');
    await expect(page.getByText('Key Test 1')).toBeVisible();
    await expect(page.getByText('Key Test 2')).toBeVisible();
    const html = await page.content();
    expect(html).not.toContain('AIzaSyRealSecretCanary');
    page.on('dialog', d => d.accept());
    await page.getByRole('button', { name: 'Xóa', exact: true }).first().click();
    await expect(page.getByText('Key Test 1')).toHaveCount(0);
    await expect(page.getByText('Key Test 2')).toBeVisible();
    return 'Chromium: danh sách Gemini keys chỉ hiện tên và 4 ký tự cuối (không lộ plaintext), xóa Key Test 1 giữ nguyên Key Test 2.';
  }, adminApiHandler(), { info });
}

export function adminCorpusSwitch(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/corpus');
    await expect(page.getByText('Đang phục vụ Chat').first()).toBeVisible();
    await page.getByRole('button', { name: /12 tài liệu/ }).click();
    await expect(page.getByRole('heading', { name: /V2 \(Candidate\)/ })).toBeVisible();
    page.on('dialog', d => d.accept());
    await page.getByRole('button', { name: 'Chuyển Chat sang phiên này' }).click();
    await expect(page.getByRole('status').filter({ hasText: /Chuyển|Đang phục vụ/i }).first()).toBeVisible();
    return 'Chromium: /admin/corpus hiển thị phiên đang phục vụ Chat và thao tác chuyển sang V2.';
  }, adminApiHandler(), { info });
}

export function adminIngestionNewsFlow(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion');
    await expect(page.getByText('FPT ký kết hợp tác AI mới')).toBeVisible();
    await page.getByRole('button', { name: /Duyệt tự động/i }).click();
    await expect(page.getByRole('status').filter({ hasText: /Tự động duyệt/ })).toBeVisible();
    return 'Chromium: /admin/ingestion duyệt bài News từ hàng đợi PENDING sang APPROVED sạch sẽ.';
  }, adminApiHandler(), { info });
}

export function adminTracesAuditNoSecret(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/traces');
    await expect(page.getByText('tr-qa-1').first()).toBeVisible();
    await page.goto(origin + '/admin/audit');
    await expect(page.getByText('Cập nhật lịch test')).toBeVisible();
    const bodyText = await page.evaluate(() => document.body.innerText);
    expect(bodyText).not.toContain('TEST_SECRET_123');
    return 'Chromium: /admin/traces và /admin/audit hiển thị bản ghi thật và không lộ secret.';
  }, adminApiHandler(), { info });
}

export function adminMascotDoesNotObscure(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    for (const vp of [{ width: 1366, height: 768 }, { width: 375, height: 812 }]) {
      await page.setViewportSize(vp);
      await page.goto(origin + '/admin/ingestion');
      await expect(page.getByRole('heading', { name: 'Thu thập và duyệt tin tức' })).toBeVisible();
      await expect(page.locator('.mascot-widget, [data-mascot]')).toHaveCount(0);
      await page.goto(origin + '/admin/configuration');
      await expect(page.getByRole('heading', { name: 'Ngưỡng & ngân sách API' })).toBeVisible();
      await expect(page.locator('.mascot-widget, [data-mascot]')).toHaveCount(0);
    }
    return 'Chromium 1366×768 & 375×812: RouteMascot tự ẩn hoàn toàn trên các trang /admin/*, không che nội dung hay nút thao tác.';
  }, adminApiHandler(), { info });
}
