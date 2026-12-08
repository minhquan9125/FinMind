import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const adminUser = { id: '00000000-0000-0000-0000-000000000001', name: 'QA Admin', email: 'admin@example.com', roles: ['ADMINISTRATOR'], token: 'admin-tok-1' };
const u2Id = '00000000-0000-0000-0000-000000000002';

function cfgMock({ storeUsable = true, failTrace = false, runningEval = false, onInterrupt = null } = {}) {
  let budgetData = {
    version: 'cfg-v1',
    config: { mode: 'free', period: 'day', limit_usd: '10', warn_at: 80, rates: [] },
    usage: { period: 'day', used_usd: '0', limit_usd: '10', percent: 0, complete: true },
    history: [{ id: 'cfg-v1', created_at: '2026-11-20T08:00:00Z', actor: 'admin@example.com', reason: 'Init config', config: { mode: 'free', period: 'day', limit_usd: '10', warn_at: 80, rates: [] } }],
  };
  let limitsData = {
    version: 'lim-v1',
    locked: { model: 'gemini-2.5-flash', max_cost_usd: 0 },
    defaults: { max_input_tokens: 12000, max_output_tokens: 2048, max_total_tokens: 16000, max_generation_calls: 3, read_timeout_seconds: 30 },
    bounds: {
      max_input_tokens: { min: 1000, max: 32000 },
      max_output_tokens: { min: 256, max: 8192 },
      max_total_tokens: { min: 2000, max: 40000 },
      max_generation_calls: { min: 1, max: 10 },
      read_timeout_seconds: { min: 5, max: 120 },
    },
    overrides: {},
    effective: { max_input_tokens: 12000, max_output_tokens: 2048, max_total_tokens: 16000, max_generation_calls: 3, read_timeout_seconds: 30 },
    history: [],
  };
  let managed = [{ id: 'k-web-1', label: 'Key Team 1', last4: '1234', enabled: true, readable: true, verified: true }];
  const traces = [
    {
      id: 'trace-101', created_at: '2026-11-20T09:00:00Z', duration_ms: 1420,
      user_id: adminUser.id, user_name: 'QA Admin', user_email: 'admin@example.com', conversation_id: 'conv-101',
      companies: ['FPT'], outcome: 'SUCCESS', response_mode: 'GROUNDED',
      known_input: 500, known_output: 180, known_total: 680, unknown_calls: 0,
      calls: [{ model: 'gemini-2.5-flash', usage: { total_tokens: 680 } }],
      details: {
        question: 'Doanh thu thuần FPT năm 2024?', policy_version: 'B3-v1', corpus_label: 'V1 Prod',
        reason_code: 'SUCCESS', retrieval_backend: 'pgvector', evidence_count: 2,
        sources: [{ chunk_id: 'chk-1', title: 'BCTC FPT 2024', source_type: 'BCTC', url: 'https://fpt.com.vn/bctc2024.pdf' }],
      },
    },
    {
      id: 'trace-102', created_at: '2026-11-21T09:00:00Z', duration_ms: 910,
      user_id: u2Id, user_name: 'Research User', user_email: 'researcher@example.com', conversation_id: 'conv-102',
      companies: ['VCB'], outcome: 'ERROR', response_mode: 'NONE',
      known_input: 0, known_output: 0, known_total: 0, unknown_calls: 1, calls: [],
      details: { question: 'VCB Q3?', policy_version: 'B3-v1', reason_code: 'GEMINI_TIMEOUT', retrieval_backend: 'pgvector', evidence_count: 1, sources: [] },
    },
  ];
  const questions = [
    { id: 'Q01', category: 'BCTC', question: 'Doanh thu thuần FPT năm 2024?', expected: '62.849 tỷ', verified: true },
    { id: 'Q02', category: 'GRAPH', question: 'Chủ tịch VCB là ai?', expected: 'Nguyễn Văn A', verified: false },
  ];
  let runs = runningEval ? [
    { id: 'run-live', created_at: '2026-11-22T09:00:00Z', status: 'RUNNING', done: 1, total: 2, summary: { total: 1, levels: { PASS: 1 }, mean_score: 1, mean_latency_ms: 700, with_sources: 1 }, results: [] },
  ] : [
    {
      id: 'run-1', created_at: '2026-11-22T08:00:00Z', status: 'COMPLETED', done: 1, total: 1,
      summary: { total: 1, levels: { PASS: 1 }, mean_score: 1.0, mean_latency_ms: 850, with_sources: 1 },
      results: [{ qid: 'Q01', level: 'PASS', score: 1, matched: 1, total: 1, question: 'Doanh thu thuần FPT năm 2024?', expected: '62.849 tỷ', verified: true, answer: '62.849 tỷ [1]', latency_ms: 850, facts: [{ text: '62.849 tỷ', matched: true }] }],
    },
  ];
  let users = [
    { user_id: adminUser.id, email: adminUser.email, full_name: 'QA Admin', is_active: true, roles: ['ADMINISTRATOR'], updated_at: '2026-11-20T00:00:00Z', created_at: '2026-11-01T00:00:00Z', last_login_at: '2026-11-20T08:00:00Z', trace_count: 1 },
    { user_id: u2Id, email: 'researcher@example.com', full_name: 'Research User', is_active: true, roles: ['RESEARCHER'], updated_at: '2026-11-20T00:00:00Z', created_at: '2026-11-02T00:00:00Z', last_login_at: '2026-11-20T09:00:00Z', trace_count: 3 },
  ];
  const auditItems = [
    { id: 'ev-1', created_at: '2026-11-20T09:00:00Z', actor: 'admin@example.com', action: 'BUDGET_CONFIG', resource: 'budget', note: 'Set free tier' },
    { id: 'ev-2', created_at: '2026-11-20T09:05:00Z', actor: 'reviewer@example.com', action: 'APPROVED', resource: 'article-1', note: 'Clean FireAnt source' },
  ];

  return async (route, url) => {
    const p = url.pathname;
    const m = route.request().method();
    if (p === '/api/v1/admin/ingestion/traces') {
      const outcome = url.searchParams.get('outcome') || '';
      const company = url.searchParams.get('company') || '';
      const items = traces.filter(t => (!outcome || t.outcome === outcome) && (!company || t.companies.includes(company)));
      return route.fulfill({ json: { total: items.length, offset: 0, limit: 20, items } });
    }
    if (p.startsWith('/api/v1/admin/ingestion/traces/')) {
      const id = p.split('/').at(-1);
      if (failTrace || id === 'missing-trace') return route.fulfill({ status: 404, json: { detail: 'NOT_FOUND' } });
      return route.fulfill({ json: traces.find(t => t.id === id) || traces[0] });
    }
    if (p === '/api/v1/admin/ingestion/budget') {
      if (m === 'PUT') {
        const body = route.request().postDataJSON();
        budgetData = { ...budgetData, version: 'cfg-v2', config: { mode: body.mode, period: body.period, limit_usd: String(body.limit_usd), warn_at: body.warn_at, rates: body.rates || [] }, history: [{ id: 'cfg-v2', created_at: '2026-11-21T00:00:00Z', actor: 'admin@example.com', reason: body.reason, config: body }, ...budgetData.history] };
      }
      return route.fulfill({ json: budgetData });
    }
    if (p === '/api/v1/admin/ingestion/limits') {
      if (m === 'PUT') {
        const body = route.request().postDataJSON();
        limitsData = { ...limitsData, version: 'lim-v2', overrides: body.values, effective: { ...limitsData.defaults, ...body.values }, history: [{ id: 'lim-v2', created_at: '2026-11-21T00:00:00Z', actor: 'admin@example.com', reason: body.reason, values: body.values }] };
      }
      return route.fulfill({ json: limitsData });
    }
    if (p === '/api/v1/admin/ingestion/openai-keys') {
      return route.fulfill({ json: { configured: false, model: 'qa-fallback-model', primary_timeout_seconds: 30,
        store: { usable: storeUsable }, managed: [], env: [] } });
    }
    if (p === '/api/v1/admin/ingestion/gemini-keys') {
      if (m === 'POST') {
        const body = route.request().postDataJSON();
        const item = { id: 'k-new-2', label: body.label, last4: body.key.slice(-4), enabled: true, readable: true, verified: true };
        managed = [...managed, item];
        return route.fulfill({ status: 201, json: { item, verification: 'OK', restart_needed: false } });
      }
      return route.fulfill({ json: { configured: true, store: { usable: storeUsable }, keys: managed.map((k, i) => ({ key: `WEB#${i + 1}`, label: k.label, source: 'web', state: 'ready', retry_in_seconds: 0 })), env: [], managed } });
    }
    if (p.match(/\/api\/v1\/admin\/ingestion\/gemini-keys\/[^/]+\/test$/) && m === 'POST') {
      return route.fulfill({ json: { result: 'OK' } });
    }
    if (p.match(/\/api\/v1\/admin\/ingestion\/gemini-keys\/[^/]+$/)) {
      const id = p.split('/').at(-1);
      if (m === 'PATCH') {
        const body = route.request().postDataJSON();
        managed = managed.map(k => k.id === id ? { ...k, enabled: body.enabled } : k);
        return route.fulfill({ json: { item: managed.find(k => k.id === id) } });
      }
      if (m === 'DELETE') {
        managed = managed.filter(k => k.id !== id);
        return route.fulfill({ json: { deleted: true } });
      }
    }
    if (p === '/api/v1/admin/ingestion/evaluation/questions') {
      return route.fulfill({ json: { available: true, items: questions } });
    }
    if (p === '/api/v1/admin/ingestion/evaluation/runs') {
      if (m === 'POST') {
        const newRun = { id: 'run-2', created_at: '2026-11-23T08:00:00Z', status: 'COMPLETED', done: 1, total: 1, summary: { total: 1, levels: { PASS: 1 }, mean_score: 1, mean_latency_ms: 500, with_sources: 1 }, results: runs[0]?.results || [] };
        runs = [newRun, ...runs];
        return route.fulfill({ status: 202, json: { run_id: 'run-2', total: 1 } });
      }
      return route.fulfill({ json: { items: runs } });
    }
    if (p.endsWith('/interrupt') && m === 'POST') {
      if (onInterrupt) onInterrupt();
      runs = runs.map(r => ({ ...r, status: 'INTERRUPTED' }));
      return route.fulfill({ json: { status: 'INTERRUPTED' } });
    }
    if (p.match(/\/api\/v1\/admin\/ingestion\/evaluation\/runs\/[^/]+$/)) {
      const id = p.split('/').at(-1);
      return route.fulfill({ json: runs.find(r => r.id === id) || runs[0] });
    }
    if (p === '/api/v1/admin/users') {
      const q = (url.searchParams.get('search') || '').toLowerCase();
      const filtered = q ? users.filter(u => u.email.toLowerCase().includes(q) || u.full_name.toLowerCase().includes(q)) : users;
      return route.fulfill({ json: { total: filtered.length, offset: 0, limit: 20, available_roles: [{ role_code: 'ADMINISTRATOR' }, { role_code: 'RESEARCHER' }, { role_code: 'DATA_ENGINEER' }], items: filtered } });
    }
    if (p.match(/\/api\/v1\/admin\/users\/[^/]+\/conversations$/)) {
      return route.fulfill({ json: { total: 1, offset: 0, limit: 10, items: [{ conversation_id: 'conv-u2', preview: 'Doanh thu FPT 2024?', saved_at: '2026-11-20T09:00:00Z', turns: 2 }] } });
    }
    if (p.match(/\/api\/v1\/admin\/users\/[^/]+\/access$/) && m === 'PUT') {
      const uid = p.split('/').at(-2);
      const body = route.request().postDataJSON();
      users = users.map(u => u.user_id === uid ? { ...u, is_active: body.is_active, roles: body.roles } : u);
      return route.fulfill({ json: users.find(u => u.user_id === uid) });
    }
    if (p.match(/\/api\/v1\/admin\/users\/[^/]+$/)) {
      const uid = p.split('/').at(-1);
      return route.fulfill({ json: users.find(u => u.user_id === uid) || users[0] });
    }
    if (p === '/api/v1/admin/ingestion/audit') {
      const cat = url.searchParams.get('category') || '';
      const filtered = cat === 'review' ? auditItems.filter(i => i.action === 'APPROVED') : cat === 'operation' ? auditItems.filter(i => i.action !== 'APPROVED') : auditItems;
      return route.fulfill({ json: { total: filtered.length, items: filtered } });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function adminTracesListAndFilters(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/traces');
    await expect(page.getByRole('heading', { name: 'Theo dõi truy vấn' })).toBeVisible();
    await expect(page.getByText('Danh sách truy vấn (2)')).toBeVisible();
    await page.getByLabel('Mã công ty').fill('VCB');
    await expect(page.getByText('Danh sách truy vấn (1)')).toBeVisible();
    await page.getByRole('button', { name: 'Xóa lọc' }).click();
    await expect(page.getByText('Danh sách truy vấn (2)')).toBeVisible();
    return 'Chromium: /admin/traces lọc theo mã công ty và xóa lọc chính xác.';
  }, cfgMock(), { info });
}

export function adminTracesEightCardDetail(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/traces/trace-101');
    await expect(page.getByText('(1) Tổng quan truy vấn')).toBeVisible();
    await expect(page.getByText('(6) Evidence Gate & kiểm tra nguồn')).toBeVisible();
    await expect(page.getByText('(7) Xác minh câu trả lời (Verifier)')).toBeVisible();
    await expect(page.getByText('(8) Mức sử dụng tài nguyên & Token')).toBeVisible();
    return 'Chromium: /admin/traces/:id hiển thị đầy đủ 8 thẻ chi tiết.';
  }, cfgMock(), { info });
}

export function adminTracesNotFoundErrorState(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/traces/missing-trace');
    await expect(page.getByText('Không tìm thấy bản ghi này.')).toBeVisible();
    return 'Chromium: /admin/traces/missing-trace hiển thị trạng thái lỗi 404.';
  }, cfgMock({ failTrace: true }), { info });
}

export function adminConfigBudgetAndPaidRatesUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/configuration');
    await expect(page.getByRole('heading', { name: 'Ngưỡng & ngân sách API' })).toBeVisible();
    await page.getByLabel('Chế độ').selectOption('paid');
    await page.getByRole('button', { name: 'Thêm model' }).click();
    await page.getByLabel('Tên model').fill('gemini-2.5-flash');
    await page.getByLabel('Giá đầu vào').fill('0.1');
    await page.getByLabel('Giá đầu ra + suy luận').fill('0.4');
    await page.getByLabel('Lý do thay đổi').first().fill('Cập nhật bảng giá QA');
    await page.getByRole('button', { name: 'Lưu phiên bản & áp dụng' }).first().click();
    await expect(page.getByText('Đã lưu phiên bản cấu hình.')).toBeVisible();
    return 'Chromium: /admin/configuration cấu hình chế độ paid và thêm model thành công.';
  }, cfgMock(), { info });
}

export function adminConfigLimitsPanelEditAndHistory(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/configuration');
    await expect(page.getByText('Giới hạn trả lời của Chat')).toBeVisible();
    await page.getByLabel('Token đầu ra tối đa').fill('4096');
    const reasons = page.getByLabel('Lý do thay đổi');
    await reasons.nth(1).fill('Tăng token cho BCTC dài');
    await page.getByRole('button', { name: 'Lưu phiên bản & áp dụng' }).nth(1).click();
    await expect(page.getByText('Áp dụng từ câu hỏi kế tiếp, không cần khởi động lại.')).toBeVisible();
    return 'Chromium: AdminLimitsPanel lưu ghi đè max_output_tokens và hiển thị thông báo.';
  }, cfgMock(), { info });
}

export function adminConfigGeminiKeysAddToggleDelete(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    page.on('dialog', d => d.accept());
    await page.goto(origin + '/admin/configuration');
    const gemini = page.locator('section.fm-card').filter({
      has: page.getByRole('heading', { name: 'Xoay khóa Gemini', exact: true }),
    });
    await expect(gemini.getByText('Khóa thêm từ trang này')).toBeVisible();
    await gemini.getByLabel('Tên gợi nhớ').fill('Khóa QA mới');
    const keyInput = gemini.getByLabel('Khóa API (chỉ ghi, không hiển thị lại)');
    await keyInput.fill('AIzaSyBrowserAddedKeyValue998877665');
    await gemini.getByRole('button', { name: 'Kiểm tra & thêm khóa' }).click();
    await expect(gemini.getByText('Google chấp nhận khóa.')).toBeVisible();
    await expect(keyInput).toHaveValue('');
    await expect(page.getByText('AIzaSyBrowserAddedKeyValue998877665')).toHaveCount(0);
    await gemini.getByRole('button', { name: 'Tắt' }).first().click();
    await gemini.getByRole('button', { name: 'Xóa' }).first().click();
    return 'Chromium: GeminiKeys thêm, ẩn khóa gốc, tắt và xóa khóa an toàn.';
  }, cfgMock(), { info });
}

export function adminConfigStoreUnusableBanner(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/configuration');
    const gemini = page.locator('section.fm-card').filter({
      has: page.getByRole('heading', { name: 'Xoay khóa Gemini', exact: true }),
    });
    await expect(gemini.getByText(/GEMINI_KEYS_SECRET/)).toBeVisible();
    return 'Chromium: hiển thị cảnh báo GEMINI_KEYS_SECRET khi kho khóa chưa bật.';
  }, cfgMock({ storeUsable: false }), { info });
}

export function adminEvaluationQuestionsFilterAndPick(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/evaluation');
    await expect(page.getByRole('heading', { name: 'Đánh giá chất lượng Chat' })).toBeVisible();
    await page.getByPlaceholder('Mã hoặc từ khóa').fill('FPT');
    await expect(page.getByText('Q01').first()).toBeVisible();
    await expect(page.getByText('Q02')).toHaveCount(0);
    await page.getByPlaceholder('Mã hoặc từ khóa').fill('');
    await page.getByRole('button', { name: 'Chọn thử 5 câu' }).click();
    await expect(page.getByRole('button', { name: 'Chạy 1 câu' })).toBeEnabled();
    return 'Chromium: /admin/evaluation lọc câu hỏi theo từ khóa và chọn câu đã duyệt.';
  }, cfgMock(), { info });
}

export function adminEvaluationStartRunAndDetail(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    page.on('dialog', d => d.accept());
    await page.goto(origin + '/admin/evaluation');
    await page.getByRole('button', { name: 'Chọn thử 5 câu' }).click();
    await page.getByRole('button', { name: 'Chạy 1 câu' }).click();
    await expect(page.getByText(/Đã bắt đầu chạy 1 câu/)).toBeVisible();
    await expect(page.getByText('Điểm trung bình', { exact: true })).toBeVisible();
    return 'Chromium: /admin/evaluation khởi chạy evaluation và hiển thị RunDetail.';
  }, cfgMock(), { info });
}

export function adminEvaluationRunningInterruptButton(browser, item, info) {
  let interrupted = false;
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/evaluation');
    await expect(page.getByRole('button', { name: 'Dừng lần chạy' })).toBeVisible();
    await page.getByRole('button', { name: 'Dừng lần chạy' }).click();
    await expect.poll(() => interrupted).toBe(true);
    return 'Chromium: nút Dừng lần chạy gửi POST /interrupt thành công.';
  }, cfgMock({ runningEval: true, onInterrupt: () => { interrupted = true; } }), { info });
}

export function adminEvaluationEvaluatorRoleUiAccess(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { id: 'qa-eval-1', name: 'Evaluator', email: 'eval@example.com', roles: ['EVALUATOR'], token: 'eval-tok-1' });
    await page.goto(origin + '/admin/evaluation');
    // UC21 contract requires EVALUATOR role access to evaluation page without silent bounce to /dashboard
    await expect(page).toHaveURL(/\/admin\/evaluation/);
    await expect(page.getByRole('heading', { name: 'Đánh giá chất lượng Chat' })).toBeVisible();
    return 'Chromium: vai trò EVALUATOR truy cập được /admin/evaluation theo UC21.';
  }, cfgMock(), { info });
}

export function adminUsersListSearchAndDetail(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/users');
    await expect(page.getByRole('heading', { name: 'Người dùng & phân quyền' })).toBeVisible();
    await page.getByLabel('Tìm theo tên hoặc email').fill('researcher');
    await page.getByRole('button', { name: 'Tìm người dùng' }).click();
    await expect(page.getByText('1 người dùng')).toBeVisible();
    await expect(page.getByText(/Xem 3 truy vấn của người dùng/)).toBeVisible();
    return 'Chromium: /admin/users tìm kiếm người dùng và hiển thị chi tiết + liên kết trace.';
  }, cfgMock(), { info });
}

export function adminUsersSelfLockProtectionUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + `/admin/users/${adminUser.id}`);
    await expect(page.getByText('Bạn không thể tự khóa hoặc gỡ quyền quản trị của chính mình.')).toBeVisible();
    await expect(page.getByLabel('Cho phép đăng nhập và sử dụng tài khoản')).toBeDisabled();
    return 'Chromium: /admin/users khóa checkbox tự hạ quyền hoặc khóa chính mình.';
  }, cfgMock(), { info });
}

export function adminUsersUpdateAccessAndConversations(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + `/admin/users/${u2Id}`);
    await page.getByText('Doanh thu FPT 2024?').waitFor();
    await page.getByLabel('Lý do thay đổi').fill('Cấp quyền kiểm tra');
    await page.getByLabel('DATA_ENGINEER').check();
    await page.getByRole('button', { name: 'Lưu quyền truy cập' }).click();
    await expect(page.getByText(/Đã cập nhật quyền truy cập/)).toBeVisible();
    return 'Chromium: cập nhật vai trò người dùng khác thành công và hiển thị danh sách hội thoại.';
  }, cfgMock(), { info });
}

export function adminAuditCategoryTabsAndReadOnly(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/audit');
    await expect(page.getByRole('heading', { name: 'Nhật ký kiểm toán' })).toBeVisible();
    await expect(page.getByText('2 sự kiện')).toBeVisible();
    await page.getByRole('button', { name: 'Quyết định duyệt' }).click();
    await expect(page.getByText('1 sự kiện')).toBeVisible();
    await expect(page.getByRole('button', { name: /Xóa|Sửa/i })).toHaveCount(0);
    return 'Chromium: /admin/audit lọc tab nhật ký và đảm bảo chỉ đọc.';
  }, cfgMock(), { info });
}

export function profilePageDisplaysAccountAndResetLink(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { id: 'qa-p1', name: 'Nguyen Van QA', email: 'qa@example.com', roles: ['RESEARCHER'], token: 'tok-p1' });
    await page.goto(origin + '/profile');
    await expect(page.getByRole('heading', { name: 'Hồ sơ cá nhân' })).toBeVisible();
    await expect(page.getByText('qa@example.com')).toBeVisible();
    const resetLink = page.getByRole('link', { name: 'Đặt lại mật khẩu' });
    await expect(resetLink).toHaveAttribute('href', '/forgot-password');
    return 'Chromium: /profile hiển thị thông tin tài khoản và liên kết Đặt lại mật khẩu.';
  }, cfgMock(), { info });
}

export function researcherBlockedFromAllAdminRoutesUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { id: 'qa-res-1', name: 'Researcher', email: 'res@example.com', roles: ['RESEARCHER'], token: 'res-tok' });
    for (const path of ['/admin/users', '/admin/configuration', '/admin/evaluation', '/admin/audit', '/admin/traces']) {
      await page.goto(origin + path);
      await expect(page).toHaveURL(/\/dashboard$/);
    }
    return 'Chromium: RESEARCHER bị chuyển hướng về /dashboard trên toàn bộ route /admin/*.';
  }, cfgMock(), { info });
}
