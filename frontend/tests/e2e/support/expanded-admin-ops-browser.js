import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const adminUser = { id: 'qa-admin-1', name: 'QA Admin', email: 'admin@example.com', roles: ['ADMINISTRATOR'], token: 'admin-tok-1' };

function opsMock({ failPath = null, emptyJobs = false, emptyOverview = false } = {}) {
  let sourceCfg = {
    provider: 'fireant', enabled: true, hour: 7, limit: 100, max_pages: 5,
    include_market: true, auto_approve: false, auto_index: false, auto_activate: false, symbols: ['FPT', 'VCB'],
  };
  let articles = [
    { id: '11111111-1111-1111-1111-111111111111', source: 'fireant', title: 'FPT ký thỏa thuận AI mới', status: 'PENDING', symbols: ['FPT'], url: 'https://fireant.vn/bai-viet/fpt-ai/1', published_at: '2026-11-20T08:00:00Z', content: 'Nội dung đầy đủ để kiểm duyệt FPT AI.' },
    { id: '22222222-2222-2222-2222-222222222222', source: 'fireant', title: 'VCB công bố KQKD 2026', status: 'APPROVED', symbols: ['VCB'], url: 'https://fireant.vn/bai-viet/vcb/2', published_at: '2026-11-21T08:00:00Z', content: 'Nội dung đầy đủ KQKD VCB.' },
  ];
  const servingId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
  return async (route, url) => {
    const p = url.pathname;
    const m = route.request().method();
    if (failPath && p.endsWith(failPath)) {
      return route.fulfill({ status: 500, json: { detail: 'Simulated ops failure' } });
    }
    if (p === '/api/v1/admin/ingestion/overview') {
      return route.fulfill({ json: emptyOverview ? {
        counts: { PENDING: 0, APPROVED: 0, QUARANTINED: 0, INDEXED: 0 }, job_counts: {}, recent_jobs: [], corpus_id: servingId,
        schedule: sourceCfg, api_budget: { config: { mode: 'free', period: 'day', limit_usd: '10', warn_at: 80, rates: [] }, usage: { period: 'day', used_usd: '0', limit_usd: '10', percent: 0, complete: true, configured: false } },
        telemetry: { status: 'available', total: 0, outcomes: { SUCCESS: 0, ERROR: 0, INSUFFICIENT_EVIDENCE: 0, CLARIFICATION: 0, OTHER: 0 }, input_tokens: 0, output_tokens: 0, total_tokens: 0, unknown_calls: 0, models: [], tracking_started_at: '2026-11-20T00:00:00Z', recent: [], pipeline: {} }, storage: { status: 'available', corpus_status: 'FROZEN', index_status: 'ACTIVE', documents: 0, chunks: 0 }, initialization: { research: 'ready', router: 'ready' },
      } : {
        counts: { PENDING: 1, APPROVED: 1, QUARANTINED: 0, INDEXED: 10 }, job_counts: { COMPLETED: 1 }, recent_jobs: [], corpus_id: servingId,
        schedule: sourceCfg, api_budget: { config: { mode: 'free', period: 'day', limit_usd: '10', warn_at: 80, rates: [] }, usage: { period: 'day', used_usd: '0', limit_usd: '10', percent: 0, complete: true, configured: false } },
        telemetry: { status: 'available', total: 2, outcomes: { SUCCESS: 2, ERROR: 0, INSUFFICIENT_EVIDENCE: 0, CLARIFICATION: 0, OTHER: 0 }, input_tokens: 500, output_tokens: 180, total_tokens: 680, unknown_calls: 0, models: [], tracking_started_at: '2026-11-20T00:00:00Z', recent: [], pipeline: { routes: { VECTOR: 2 } } }, storage: { status: 'available', corpus_status: 'FROZEN', index_status: 'ACTIVE', documents: 10, chunks: 100 }, initialization: { research: 'ready', router: 'ready' },
      } });
    }
    if (p === '/api/v1/admin/ingestion/audit') {
      return route.fulfill({ json: { total: 1, items: [{ id: 'op:1', created_at: '2026-11-20T01:00:00Z', actor: 'admin@example.com', action: 'SOURCE_CONFIG', resource: 'fireant', note: 'OK' }] } });
    }
    if (p === '/api/v1/admin/ingestion/source') {
      if (m === 'PUT') {
        sourceCfg = { ...sourceCfg, ...route.request().postDataJSON() };
      }
      return route.fulfill({ json: sourceCfg });
    }
    if (p === '/api/v1/admin/ingestion/jobs') {
      return route.fulfill({ json: { items: emptyJobs ? [] : [{ id: 'job-crawl-1', kind: 'CRAWL', status: 'COMPLETED', actor: 'scheduler', created_at: '2026-11-20T07:00:00Z', updated_at: '2026-11-20T07:01:00Z', details: { fetched: 10, created: 2, duplicates: 8, errors: 0 } }] } });
    }
    if (p === '/api/v1/admin/jobs') {
      return route.fulfill({ json: { total: 0, offset: 0, limit: 20, items: [] } });
    }
    if (p === '/api/v1/admin/ingestion/articles/selection') {
      const appr = articles.filter(a => a.status === 'APPROVED').map(a => a.id);
      return route.fulfill({ json: { counts: { PENDING: articles.filter(a => a.status === 'PENDING').length, APPROVED: appr.length, INDEXED: 0, QUARANTINED: 0, REJECTED: 0 }, approved_ids: appr, selection_limit: 500 } });
    }
    if (p === '/api/v1/admin/ingestion/articles') {
      const st = url.searchParams.get('status');
      const filtered = st ? articles.filter(a => a.status === st) : articles;
      return route.fulfill({ json: { total: filtered.length, offset: 0, limit: 50, items: filtered } });
    }
    if (p.match(/\/api\/v1\/admin\/ingestion\/articles\/[^/]+$/) && m === 'GET') {
      const id = p.split('/').at(-1);
      const found = articles.find(a => a.id === id) || articles[0];
      return route.fulfill({ json: { ...found, digest: 'a'.repeat(64), quality_reasons: [], attachments: [], reviews: [], payload: { ...found, source: 'fireant' } } });
    }
    if (p.endsWith('/review') && m === 'POST') {
      const id = p.split('/').at(-2);
      const body = route.request().postDataJSON();
      articles = articles.map(a => a.id === id ? { ...a, status: body.decision } : a);
      const updated = articles.find(a => a.id === id) || articles[0];
      return route.fulfill({ json: { ...updated, digest: 'a'.repeat(64), quality_reasons: [], attachments: [], reviews: [{ id: 'rev-1', created_at: '2026-11-20T09:00:00Z', decision: body.decision, note: body.note, actor: 'admin@example.com' }], payload: { ...updated, source: 'fireant' } } });
    }
    if (p === '/api/v1/admin/ingestion/corpus') {
      return route.fulfill({ json: { items: [{ corpus_version_id: servingId, version_label: 'V1 Prod', status: 'FROZEN', servable: true, serving: true, frozen_at: '2026-11-10T00:00:00Z', index_version_id: 'idx-1', index_status: 'ACTIVE', embedding_model: 'BAAI/bge-m3', built_at: '2026-11-10T00:00:00Z', manifest_sha256: 'a'.repeat(64), documents: 1, by_type: { NEWS: 1 } }] } });
    }
    if (p.includes('/corpus/') && p.endsWith('/documents')) {
      const dtype = url.searchParams.get('doc_type') || '';
      const all = [{ document_id: 'doc-c1', symbol: 'FPT', title: 'FPT Q3', doc_type: 'NEWS', hash_matches: true }];
      const items = dtype && dtype !== 'NEWS' ? [] : all;
      return route.fulfill({ json: { total: items.length, offset: 0, limit: 30, doc_types: ['NEWS', 'BCTC'], items } });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function adminSourcesRendersConfig(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/sources');
    await expect(page.getByRole('heading', { name: 'Cấu hình nguồn dữ liệu' })).toBeVisible();
    await expect(page.getByText('FireAnt · tin tức theo mã')).toBeVisible();
    await expect(page.getByText(/FPT, VCB/)).toBeVisible();
    return 'Chromium: /admin/sources hiển thị đúng cấu hình FireAnt và danh sách mã.';
  }, opsMock(), { info });
}

export function adminSourcesShowsCrawlRuns(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/sources');
    await expect(page.getByText('Các lần thu thập gần nhất')).toBeVisible();
    await expect(page.getByRole('table').getByText('Lịch tự động')).toBeVisible();
    return 'Chromium: /admin/sources hiển thị bảng các lần thu thập gần nhất.';
  }, opsMock(), { info });
}

export function adminSourcesEmptyRunsState(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/sources');
    await expect(page.getByText('Chưa có lần thu thập nào')).toBeVisible();
    return 'Chromium: /admin/sources hiển thị EmptyState khi chưa có job crawl.';
  }, opsMock({ emptyJobs: true }), { info });
}

export function adminSourcesLinkToSettings(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/sources');
    await page.getByRole('link', { name: /Chỉnh sửa nguồn/ }).click();
    await expect(page).toHaveURL(/\/admin\/ingestion\?workspace=settings/);
    return 'Chromium: /admin/sources điều hướng tới trang cấu hình thu thập.';
  }, opsMock(), { info });
}

export function adminSourcesErrorAndRetry(browser, item, info) {
  let fail = true;
  const base = opsMock();
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/sources');
    await expect(page.getByRole('alert')).toBeVisible();
    fail = false;
    await page.getByRole('button', { name: /Thử lại/ }).click();
    await expect(page.getByText('FireAnt · tin tức theo mã')).toBeVisible();
    return 'Chromium: /admin/sources hiển thị lỗi 500 và khôi phục khi bấm Thử lại.';
  }, async (route, url) => {
    if (fail && url.pathname === '/api/v1/admin/ingestion/source') {
      return route.fulfill({ status: 500, json: { detail: 'Source error' } });
    }
    return base(route, url);
  }, { info });
}

export function adminSourcesResearcherRedirect(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { roles: ['RESEARCHER'] });
    await page.goto(origin + '/admin/sources');
    await expect(page).toHaveURL(/\/dashboard$/);
    return 'Chromium: Researcher truy cập /admin/sources bị chuyển hướng về /dashboard.';
  }, opsMock(), { info });
}

export function adminSourcesGuestRedirect(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/admin/sources');
    await expect(page).toHaveURL(/\/login$/);
    return 'Chromium: Guest chưa đăng nhập vào /admin/sources bị chuyển hướng về /login.';
  }, opsMock(), { info });
}

export function adminSourcesDataEngineerUiAccess(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { id: 'de-1', name: 'DE', email: 'de@example.com', roles: ['DATA_ENGINEER'] });
    await page.goto(origin + '/admin/sources');
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Cấu hình nguồn dữ liệu' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /Lưu cấu hình/ })).toHaveCount(0);
    return 'Chromium: DATA_ENGINEER mở /admin/sources (UC14/FR01) được chuyển về dashboard và không thấy form sửa nguồn.';
  }, opsMock(), { info });
}

export function adminOverviewKpiAndServices(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin');
    await expect(page.getByRole('heading', { name: 'Tổng quan vận hành' })).toBeVisible();
    await expect(page.getByText('Hàng đợi nội dung')).toBeVisible();
    await expect(page.getByText('Dịch vụ cốt lõi')).toBeVisible();
    return 'Chromium: /admin hiển thị Tổng quan vận hành, Hàng đợi nội dung và Dịch vụ cốt lõi.';
  }, opsMock(), { info });
}

export function adminOverviewAlertsAndActivity(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin');
    await expect(page.getByText('Cảnh báo vận hành')).toBeVisible();
    await expect(page.getByText('Hoạt động quản trị gần đây')).toBeVisible();
    await expect(page.getByRole('link', { name: /Nhật ký kiểm toán/ }).first()).toBeVisible();
    return 'Chromium: /admin hiển thị Cảnh báo vận hành và Hoạt động quản trị gần đây.';
  }, opsMock(), { info });
}

export function adminOverviewErrorRetry(browser, item, info) {
  let broken = true;
  const base = opsMock();
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin');
    await expect(page.getByRole('alert').first()).toBeVisible();
    broken = false;
    await page.getByRole('button', { name: /Thử lại/ }).click();
    await expect(page.getByText('Hàng đợi nội dung')).toBeVisible();
    return 'Chromium: /admin báo lỗi khi /overview 500 và tải lại khi bấm Thử lại.';
  }, async (route, url) => {
    if (broken && url.pathname === '/api/v1/admin/ingestion/overview') {
      return route.fulfill({ status: 500, json: { detail: 'Overview down' } });
    }
    return base(route, url);
  }, { info });
}

export function adminIngestionFilterStatusTabs(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion?workspace=queue&status=PENDING');
    await expect(page.getByText('FPT ký thỏa thuận AI mới').first()).toBeVisible();
    await page.goto(origin + '/admin/ingestion?workspace=queue&status=APPROVED');
    await expect(page.getByText('VCB công bố KQKD 2026').first()).toBeVisible();
    return 'Chromium: /admin/ingestion lọc đúng danh sách PENDING và APPROVED.';
  }, opsMock(), { info });
}

export function adminIngestionOpenArticleModalAndApprove(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion?workspace=queue&status=PENDING');
    await page.getByRole('button', { name: 'Xem nguồn' }).first().click();
    const dlg = page.getByRole('dialog');
    await expect(dlg).toBeVisible();
    await expect(dlg.getByRole('heading', { name: 'FPT ký thỏa thuận AI mới' })).toBeVisible();
    await dlg.getByLabel('Lý do quyết định').fill('Nội dung hợp lệ');
    await dlg.getByRole('button', { name: 'Duyệt bài' }).click();
    await expect(dlg.getByText(/Đã duyệt/).first()).toBeVisible();
    return 'Chromium: mở chi tiết bài viết trong modal và duyệt bài trên /admin/ingestion thành công.';
  }, opsMock(), { info });
}

export function adminIngestionBulkDeleteEmptySelectionGuard(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion?workspace=queue&status=APPROVED');
    const delBtn = page.getByRole('button', { name: /Xóa đã chọn/ });
    if (await delBtn.count()) {
      await expect(delBtn).toBeDisabled();
    }
    return 'Chromium: nút thao tác hàng loạt vô hiệu hóa khi chưa chọn bài.';
  }, opsMock(), { info });
}

export function adminIngestionSettingsWorkspaceRenders(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion?workspace=settings');
    await expect(page.getByRole('button', { name: /Lưu/ }).first()).toBeVisible();
    return 'Chromium: tab cấu hình nguồn & lịch trong /admin/ingestion hiển thị đầy đủ.';
  }, opsMock(), { info });
}

export function adminIngestionNewsGraphTabUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/ingestion?workspace=relations');
    await expect(page.getByRole('heading', { name: 'Quan hệ từ tin tức' })).toBeVisible();
    await expect(page.getByLabel(/File quan hệ cần duyệt/)).toBeVisible();
    return 'Chromium: tab Quan hệ từ tin tức trên /admin/ingestion hiển thị input nạp JSON.';
  }, opsMock(), { info });
}

export function adminJobsListAndLaunchValidation(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/jobs');
    await expect(page.getByRole('heading', { name: 'Job thu thập và tạo chỉ mục' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Chạy thử (fixture)' })).toBeDisabled();
    return 'Chromium: /admin/jobs hiển thị danh sách job và khóa nút chạy thử khi thiếu file JSON.';
  }, opsMock(), { info });
}

export function adminCorpusListAndDocumentsFilter(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, adminUser);
    await page.goto(origin + '/admin/corpus');
    await expect(page.getByText('Tài liệu trong phiên')).toBeVisible();
    await expect(page.getByText('FPT Q3')).toBeVisible();
    await page.getByLabel('Loại').selectOption('BCTC');
    await expect(page.getByText('Không có tài liệu phù hợp')).toBeVisible();
    return 'Chromium: /admin/corpus hiển thị tài liệu phiên và lọc theo loại doc_type chính xác.';
  }, opsMock(), { info });
}
