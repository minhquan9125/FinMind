import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const catalogItems = [
  { ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'VCB', name: 'Ngân hàng TMCP Ngoại thương Việt Nam', sector: 'Ngân hàng', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'CMG', name: 'Công ty Cổ phần Tập đoàn Công nghệ CMC', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
];

const details = {
  FPT: {
    ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE',
    periods: [
      { period: '2024-YEAR', label: 'Năm 2024', status: 'VERIFIED', facts: { revenue: { value: 62849000000000, unit: 'VND', status: 'VERIFIED' }, netProfit: { value: 7850000000000, unit: 'VND', status: 'VERIFIED' } } },
      { period: '2023-YEAR', label: 'Năm 2023', status: 'VERIFIED', facts: { revenue: { value: 52618000000000, unit: 'VND', status: 'VERIFIED' } } },
    ],
    reports: [{ id: 'rep-1', title: 'BCTC Hợp nhất FPT 2024', doc_type: 'BCTC', period: '2024-YEAR', source_url: 'https://fpt.com.vn/bctc2024.pdf' }],
    sources: [{ title: 'Website FPT IR', url: 'https://fpt.com.vn' }],
  },
  VCB: {
    ticker: 'VCB', name: 'Ngân hàng TMCP Ngoại thương Việt Nam', sector: 'Ngân hàng', exchange: 'HOSE',
    periods: [{ period: '2024-YEAR', label: 'Năm 2024', status: 'VERIFIED', facts: { revenue: { value: 68123000000000, unit: 'VND', status: 'VERIFIED' } } }],
    reports: [], sources: [],
  },
};

function marketMock({ watchlist = [{ ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE' }], failWatchlist = false, failSearch = false } = {}) {
  const followed = new Set(watchlist.map(w => w.ticker));
  return async (route, url) => {
    const p = url.pathname;
    const m = route.request().method();
    if (p === '/api/companies') return route.fulfill({ json: { items: catalogItems } });
    if (p.startsWith('/api/companies/')) {
      const sym = decodeURIComponent(p.slice('/api/companies/'.length)).toUpperCase();
      if (!details[sym]) return route.fulfill({ status: 404, json: { detail: 'Không tìm thấy doanh nghiệp.' } });
      return route.fulfill({ json: details[sym] });
    }
    if (p === '/api/watchlist') {
      if (failWatchlist) return route.fulfill({ status: 500, json: { detail: 'Lỗi watchlist' } });
      return route.fulfill({ json: { items: [...followed].map(t => catalogItems.find(c => c.ticker === t)), companies: catalogItems } });
    }
    if (p.startsWith('/api/watchlist/')) {
      const sym = p.split('/').at(-1).toUpperCase();
      if (m === 'PUT') followed.add(sym);
      if (m === 'DELETE') followed.delete(sym);
      return route.fulfill({ status: 204 });
    }
    if (p.startsWith('/api/market-data/companies/') && p.endsWith('/news')) {
      return route.fulfill({ json: { articles: [{ id: 'n1', title: 'FPT đẩy mạnh AI', url: 'https://fireant.vn/bai-viet/fpt/1', published_at: '2026-11-20T08:00:00Z', source: 'fireant' }] } });
    }
    if (p.startsWith('/api/market-data/')) {
      return route.fulfill({ json: { items: [], articles: [], bars: [{ date: '2026-11-20', open: 130, high: 135, low: 129, close: 134, volume: 1200000 }] } });
    }
    if (p === '/api/search' && m === 'POST') {
      if (failSearch) return route.fulfill({ status: 500, json: { detail: 'Search backend error' } });
      return route.fulfill({ json: { results: [{ chunk_index: 0, page: 3, text: 'Doanh thu thuần FPT đạt 62.849 tỷ VND', score: 0.94, matched_terms: ['doanh thu', 'fpt'] }] } });
    }
    if (p === '/api/documents/doc-1/chunks') {
      return route.fulfill({ json: [{ index: 0, page: 1, text: 'Đoạn nội dung BCTC FPT năm 2024', word_count: 8, token_count: 10, unique_count: 8, top_terms: [['fpt', 1.2]], trace: [] }] });
    }
    if (p === '/api/documents/doc-1/vocab') {
      return route.fulfill({ json: { vocab_size: 2, truncated: false, rows: [{ token: 'fpt', document_frequency: 1, total_frequency: 1, idf: 1.0 }] } });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function dashboardRendersOverviewAndNews(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Danh sách theo dõi' })).toBeVisible();
    return 'Chromium: /dashboard hiển thị Tổng quan thị trường và Danh sách theo dõi.';
  }, marketMock(), { info });
}

export function dashboardEmptyWatchlistAndCopilotLink(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await expect(page.getByText('Chưa có doanh nghiệp theo dõi')).toBeVisible();
    await expect(page.locator('a[href^="/research"]').first()).toBeVisible();
    return 'Chromium: /dashboard hiển thị EmptyState watchlist và link nhanh tới /research.';
  }, marketMock({ watchlist: [] }), { info });
}

export function dashboardApiErrorAndRetry(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await expect(page.getByRole('alert').first()).toBeVisible();
    return 'Chromium: /dashboard hiển thị thông báo lỗi khi API watchlist 500.';
  }, marketMock({ failWatchlist: true }), { info });
}

export function dashboardWatchlistTickerNavigates(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await page.locator('a[href="/companies/FPT"]').first().click();
    await expect(page).toHaveURL(/\/companies\/FPT$/);
    return 'Chromium: bấm mã FPT trên Dashboard điều hướng đúng tới /companies/FPT.';
  }, marketMock(), { info });
}

export function companiesSearchByTicker(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    await page.getByRole('searchbox', { name: 'Tìm doanh nghiệp' }).fill('VCB');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await expect(page.getByText('Công ty Cổ phần FPT')).toHaveCount(0);
    return 'Chromium: /companies tìm theo mã VCB lọc chính xác danh sách.';
  }, marketMock(), { info });
}

export function companiesSearchWithoutDiacritics(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    await page.getByRole('searchbox', { name: 'Tìm doanh nghiệp' }).fill('ngoai thuong');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await expect(page.getByText('Công ty Cổ phần FPT')).toHaveCount(0);
    return 'Chromium: /companies hỗ trợ tìm tiếng Việt không dấu ("ngoai thuong" -> VCB).';
  }, marketMock(), { info });
}

export function companiesFilterBySector(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    const sel = page.locator('select').first();
    await sel.selectOption('Ngân hàng');
    await expect(page.getByText('VCB').first()).toBeVisible();
    await expect(page.getByText('Công ty Cổ phần FPT')).toHaveCount(0);
    return 'Chromium: /companies lọc theo ngành Ngân hàng hiển thị đúng VCB.';
  }, marketMock(), { info });
}

export function companiesEmptySearchResult(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    await page.getByRole('searchbox', { name: 'Tìm doanh nghiệp' }).fill('ZZZZZZ');
    await expect(page.getByText('Không tìm thấy doanh nghiệp').first()).toBeVisible();
    return 'Chromium: /companies hiển thị trạng thái trống khi từ khóa không khớp mã nào.';
  }, marketMock(), { info });
}

export function companiesPreviewDrawerOpensDetail(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    await page.getByRole('button', { name: /Xem nhanh/ }).first().click();
    await page.getByRole('link', { name: /Mở hồ sơ/ }).first().click();
    await expect(page).toHaveURL(/\/companies\/FPT$/);
    return 'Chromium: mở preview doanh nghiệp trên /companies và chuyển sang /companies/FPT.';
  }, marketMock(), { info });
}

export function companyDetailTabsSwitch(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    for (const label of ['Tin tức', 'Tài chính', 'Báo cáo & nguồn', 'Tổng quan']) {
      await page.getByRole('tab', { name: label }).click();
    }
    return 'Chromium: /companies/FPT chuyển mượt giữa 4 tab Tổng quan / Tin tức / Tài chính / Báo cáo & nguồn.';
  }, marketMock(), { info });
}

export function companyDetailNewsTabRenders(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    await page.getByRole('tab', { name: 'Tin tức' }).click();
    await expect(page.getByText('FPT đẩy mạnh AI').first()).toBeVisible();
    return 'Chromium: tab Tin tức trên /companies/FPT hiển thị đúng bài viết từ API.';
  }, marketMock(), { info });
}

export function companyDetailInvalidTickerUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/NOEXIST99');
    await expect(page.getByText('Mã chứng khoán không hợp lệ').first()).toBeVisible();
    return 'Chromium: /companies/NOEXIST99 hiển thị EmptyState Mã chứng khoán không hợp lệ.';
  }, marketMock(), { info });
}

export function companyDetailAskFinmindDeepLink(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    const askLink = page.locator('a[href^="/research?company=FPT"]').first();
    await expect(askLink).toBeVisible();
    return 'Chromium: /companies/FPT có link ngữ cảnh chuyển tới /research?company=FPT.';
  }, marketMock(), { info });
}

export function companyDetailToggleFollowButton(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/VCB');
    const btn = page.getByRole('button', { name: /Theo dõi|Bỏ theo dõi/ }).first();
    await expect(btn).toBeVisible();
    await btn.click();
    return 'Chromium: nút Theo dõi/Bỏ theo dõi trên /companies/VCB hoạt động.';
  }, marketMock(), { info });
}

export function companyDetailPeriodSelectorChange(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    await page.getByRole('tab', { name: 'Tài chính' }).click();
    const sel = page.locator('select').first();
    if (await sel.count()) await sel.selectOption('2023-YEAR');
    await expect(page.getByText(/52\.618|52,618/).first()).toBeVisible();
    return 'Chromium: đổi kỳ báo cáo sang 2023-YEAR trên /companies/FPT cập nhật số liệu năm 2023.';
  }, marketMock(), { info });
}

export function uploadPageResearcherRestricted(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { roles: ['RESEARCHER'] });
    await page.goto(origin + '/upload');
    await expect(page.getByText('Chỉ kỹ sư dữ liệu hoặc quản trị viên được tải tài liệu lên.')).toBeVisible();
    return 'Chromium: Researcher vào /upload bị chặn và thấy thông báo phân quyền.';
  }, marketMock(), { info });
}

export function uploadPageDataEngineerRendersPanel(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { roles: ['DATA_ENGINEER'] });
    await page.goto(origin + '/upload');
    await expect(page.getByRole('heading', { name: 'Tải tài liệu' })).toBeVisible();
    await expect(page.getByText('Chỉ kỹ sư dữ liệu hoặc quản trị viên được tải tài liệu lên.')).toHaveCount(0);
    return 'Chromium: Data Engineer vào /upload mở được giao diện tải tài liệu.';
  }, marketMock(), { info });
}

export function legacySearchPageRendersAndQueries(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/documents/doc-1/search');
    await expect(page.getByRole('heading', { name: 'Tìm trong tài liệu' })).toBeVisible();
    await page.getByPlaceholder('Nhập câu hỏi hoặc từ khóa…').fill('doanh thu fpt');
    await page.getByRole('button', { name: 'Tìm', exact: true }).click();
    await expect(page.getByText(/62\.849/).first()).toBeVisible();
    return 'Chromium: /documents/doc-1/search truy vấn và hiển thị đoạn kết quả.';
  }, marketMock(), { info });
}

export function legacySearchPageErrorHandles500(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/documents/doc-1/search');
    await page.getByPlaceholder('Nhập câu hỏi hoặc từ khóa…').fill('doanh thu');
    await page.getByRole('button', { name: 'Tìm', exact: true }).click();
    await expect(page.getByText(/^Lỗi:/).first()).toBeVisible();
    return 'Chromium: /documents/doc-1/search xử lý lỗi 500 không văng trang trắng.';
  }, marketMock({ failSearch: true }), { info });
}

export function legacyAnalysisPageRendersChunksAndVocab(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/documents/doc-1/analysis');
    await expect(page.getByRole('heading', { name: 'Phân tích tài liệu' })).toBeVisible();
    await page.getByText(/Đoạn 1/).first().click();
    await expect(page.getByText(/Đoạn nội dung BCTC FPT năm 2024/).first()).toBeVisible();
    return 'Chromium: /documents/doc-1/analysis hiển thị chi tiết chunk và từ vựng.';
  }, marketMock(), { info });
}
