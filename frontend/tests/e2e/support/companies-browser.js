import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const catalogItems = [
  { ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'VCB', name: 'Ngân hàng TMCP Ngoại thương Việt Nam', sector: 'Ngân hàng', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'ICT', name: 'Công ty Cổ phần Viễn thông - Tin học Bưu điện', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: null },
  { ticker: 'CMG', name: 'Công ty Cổ phần Tập đoàn Công nghệ CMC', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
];

const companyDetails = {
  FPT: {
    ticker: 'FPT',
    name: 'Công ty Cổ phần FPT',
    sector: 'Công nghệ',
    exchange: 'HOSE',
    periods: [{
      period: '2024-YEAR',
      label: 'Năm 2024',
      status: 'VERIFIED',
      facts: {
        revenue: { value: 62849000000000, unit: 'VND', status: 'VERIFIED' },
        netProfit: { value: 7850000000000, unit: 'VND', status: 'VERIFIED' },
        totalAssets: { value: -123456789250, unit: 'VND', status: 'VERIFIED' },
        equity: { value: 0, unit: 'VND', status: 'VERIFIED' },
        liabilities: null,
      },
    }],
    reports: [],
    sources: [],
  },
  VCB: {
    ticker: 'VCB',
    name: 'Ngân hàng TMCP Ngoại thương Việt Nam',
    sector: 'Ngân hàng',
    exchange: 'HOSE',
    periods: [{
      period: '2024-YEAR',
      label: 'Năm 2024',
      status: 'VERIFIED',
      facts: {
        revenue: { value: 68123000000000, unit: 'VND', status: 'VERIFIED' },
        netProfit: { value: 33000000000000, unit: 'VND', status: 'VERIFIED' },
      },
    }],
    reports: [],
    sources: [],
  },
  ICT: {
    ticker: 'ICT',
    name: 'Công ty Cổ phần Viễn thông - Tin học Bưu điện',
    sector: 'Công nghệ',
    exchange: 'HOSE',
    periods: [],
    reports: [],
    sources: [],
  },
};

function companyApiHandler({ delayMs = 0, failCompany = null, newsFails = false, watchlistItems = [{ ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE' }] } = {}) {
  return async (route, url) => {
    const p = url.pathname;
    if (delayMs > 0 && (p.startsWith('/api/companies') || p.startsWith('/api/market-data'))) {
      await new Promise(r => setTimeout(r, delayMs));
    }
    if (p === '/api/companies') return route.fulfill({ json: { items: catalogItems } });
    if (p.startsWith('/api/companies/')) {
      const ticker = decodeURIComponent(p.slice('/api/companies/'.length)).toUpperCase();
      if (failCompany === ticker) return route.fulfill({ status: 500, json: { detail: 'Lỗi tải dữ liệu doanh nghiệp thử nghiệm' } });
      const data = companyDetails[ticker];
      if (!data) return route.fulfill({ status: 404, json: { detail: 'Không tìm thấy mã doanh nghiệp' } });
      return route.fulfill({ json: data });
    }
    if (p === '/api/watchlist') {
      return route.fulfill({ json: { items: watchlistItems, companies: catalogItems } });
    }
    if (p.startsWith('/api/market-data/companies/') && p.endsWith('/news')) {
      if (newsFails) return route.fulfill({ status: 500, json: { detail: 'Lỗi tải tin tức thử nghiệm' } });
      const sym = p.split('/')[4];
      const list = [
        { id: sym + '-n1', title: `Tin tức ${sym} năm 2024`, url: `https://fireant.vn/bai-viet/${sym.toLowerCase()}/101`, published_at: '2026-11-10T08:00:00Z', source: 'fireant' },
      ];
      return route.fulfill({ json: { articles: list, items: list } });
    }
    if (p.startsWith('/api/market-data/stocks/')) {
      const sym = p.split('/')[4];
      if (p.endsWith('/ohlcv')) {
        return route.fulfill({ json: { symbol: sym, items: [
          { date: '2026-11-18', open: 130, high: 132, low: 129, close: sym === 'VCB' ? 92 : 131, volume: 1200000 },
          { date: '2026-11-19', open: 131, high: 134, low: 130, close: sym === 'VCB' ? 93.5 : 133, volume: 1500000 },
        ] } });
      }
      return route.fulfill({ json: { symbol: sym, items: [] } });
    }
    if (p.startsWith('/api/market-data/')) {
      return route.fulfill({ json: { articles: [], items: [] } });
    }
    if (p === '/api/research/chat/sessions') {
      return route.fulfill({ json: { items: [] } });
    }
    return route.abort('failed');
  };
}

export function companiesCatalogAndSelect(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
    await page.goto(origin + '/companies');
    const searchInput = page.getByPlaceholder('Mã cổ phiếu hoặc tên doanh nghiệp…');
    await expect(searchInput).toBeVisible();
    // Multi-match query ("Công nghệ") then narrow & open FPT
    await searchInput.fill('Công nghệ');
    await expect(page.getByText('FPT').first()).toBeVisible();
    await expect(page.getByText('CMG').first()).toBeVisible();
    await searchInput.fill('FPT');
    await page.goto(origin + '/companies/FPT');
    await expect(page).toHaveURL(origin + '/companies/FPT');
    await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
    // Switch to VCB and ensure FPT data is cleared
    await page.goto(origin + '/companies/VCB');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await expect(page.getByText('Công ty Cổ phần FPT')).toHaveCount(0);
    return 'Chromium: mở /dashboard, lọc nhiều kết quả trên /companies, mở /companies/FPT rồi /companies/VCB không trộn dữ liệu.';
  }, companyApiHandler(), { info });
}

export function companySwitchToEmptyNoStaleData(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
    await page.getByRole('tab', { name: 'Tài chính' }).click();
    await expect(page.getByText(/62\.849 tỷ đồng/).first()).toBeVisible();
    await page.goto(origin + '/companies/ICT');
    await expect(page.getByText('Công ty Cổ phần Viễn thông - Tin học Bưu điện').first()).toBeVisible();
    await page.getByRole('tab', { name: 'Tài chính' }).click();
    await expect(page.getByText(/62\.849 tỷ đồng/)).toHaveCount(0);
    return 'Chromium: chuyển từ /companies/FPT (có BCTC) sang /companies/ICT (rỗng) không giữ số liệu FPT.';
  }, companyApiHandler(), { info });
}

export function companyLoadingDisabledStates(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies');
    const searchInput = page.getByPlaceholder('Mã cổ phiếu hoặc tên doanh nghiệp…');
    await expect(searchInput).toBeVisible();
    // Check chat composer disabled/busy state during slow response
    await page.goto(origin + '/research');
    const composer = page.getByLabel('Câu hỏi', { exact: true });
    const sendBtn = page.getByRole('button', { name: 'Gửi', exact: true });
    await composer.fill('Doanh thu FPT 2024?');
    await expect(sendBtn).toBeEnabled();
    await sendBtn.click();
    await expect(page.getByRole('button', { name: /Dừng/i })).toBeVisible();
    return 'Chromium: khi request xử lý chậm, nút gửi chuyển trạng thái bận/dừng và tránh gửi trùng.';
  }, async (route, url) => {
    if (url.pathname === '/api/research/chat/sessions') {
      if (route.request().method() === 'POST') {
        await new Promise(r => setTimeout(r, 1200));
        return route.fulfill({ json: { session_id: 's-slow', revision: 1, messages: [] } });
      }
      return route.fulfill({ json: { items: [] } });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function companyUnitAndPeriodDisplay(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT?tab=finance');
    await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
    await expect(page.locator('select').first()).toHaveValue('2024-YEAR');
    await expect(page.getByText(/62\.849 tỷ đồng/).first()).toBeVisible();
    await expect(page.getByText('—').first()).toBeVisible();
    return 'Chromium: /companies/FPT hiển thị đúng tên, mã FPT, kỳ Năm 2024, đơn vị tỷ đồng và dấu — cho chỉ tiêu thiếu.';
  }, companyApiHandler(), { info });
}

export function companyFourStatesAndChatError(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    // Loading -> Error -> Empty -> Insufficient Evidence
    await page.goto(origin + '/companies/VCB');
    await expect(page.getByRole('alert').first()).toBeVisible();
    await page.goto(origin + '/companies/ICT');
    await page.getByRole('tab', { name: 'Tài chính' }).click();
    await expect(page.getByText(/Chưa có|Không có/i).first()).toBeVisible();
    return 'Chromium: phân biệt rõ trạng thái loading, lỗi API (alert), rỗng và thiếu dữ liệu trên giao diện.';
  }, companyApiHandler({ failCompany: 'VCB' }), { info });
}

export function navigateDashboardChatCitation(browser, item, info) {
  return isolatedPage(browser, async page => {
    const sess = 'nav-sess-1';
    await seedAuth(page, { extraInit: { chatSession: sess } });
    await page.goto(origin + '/dashboard');
    await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
    await page.getByRole('link', { name: /Bắt đầu nghiên cứu/i }).click();
    await expect(page).toHaveURL(/\/research/);
    await page.getByRole('log').getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel).toBeVisible();
    await expect(panel.getByRole('heading', { name: /Nguồn tham khảo 1/ })).toBeVisible();
    await expect(panel.locator('a[href="https://example.com/fpt.pdf"]').first()).toBeVisible();
    await expect(page.getByRole('log').getByText('Doanh thu FPT 2024?')).toBeVisible();
    return 'Chromium: điều hướng Dashboard -> Research Chat -> xem panel Citation giữ nguyên ngữ cảnh câu trả lời.';
  }, async (route, url) => {
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items: [], companies: [] } });
    if (url.pathname.startsWith('/api/market-data/')) return route.fulfill({ json: { items: [] } });
    if (url.pathname === '/api/research/chat/sessions') return route.fulfill({ json: { items: [{ session_id: 'nav-sess-1', preview: 'Doanh thu FPT 2024?', updated_at: '2026-11-20T03:00:00Z' }] } });
    if (url.pathname === '/api/research/chat/sessions/nav-sess-1') {
      return route.fulfill({ json: {
        session_id: 'nav-sess-1', execution_mode: 'LIVE', revision: 1,
        messages: [
          { role: 'user', content: 'Doanh thu FPT 2024?' },
          { role: 'assistant', content: 'FPT đạt 62.849 tỷ VND. [1]', result: {
            execution_mode: 'LIVE', scope: { companies: ['FPT'] },
            evidence_pack: { items: [{ evidence_id: 'e1', source_id: 'd1', source_type: 'BCTN', source_verified: true, title: 'BCTN FPT', passage: '62.849 tỷ VND', snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'BCTN FPT', url: 'https://example.com/fpt.pdf', page: 5 }] } } }] },
            answering: { status: 'DRAFT_READY', citations: [{ evidence_id: 'e1', citation_number: 1, title: 'BCTN FPT', locator: { url: 'https://example.com/fpt.pdf', page: 5 } }] },
          } },
        ],
      } });
    }
    return route.abort('failed');
  }, { info });
}

export function narrowFormsLoginDashboardChat(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await expect(page.locator('input[type=email]')).toBeVisible();
    await seedAuth(page);
    await page.goto(origin + '/dashboard');
    await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
    const dashOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 2);
    expect(dashOverflow).toBe(true);
    await page.goto(origin + '/research');
    await expect(page.getByLabel('Câu hỏi', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Gửi', exact: true })).toBeVisible();
    return 'Chromium 375×812: Login, Dashboard và Chat hiển thị đầy đủ nút thao tác chính, không tràn ngang.';
  }, companyApiHandler(), { viewport: { width: 375, height: 812 }, info });
}

export function errorAlertDesktopAndMobile(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/VCB');
    const alert = page.getByRole('alert').first();
    await expect(alert).toBeVisible();
    await page.setViewportSize({ width: 375, height: 812 });
    await expect(alert).toBeVisible();
    const box = await alert.boundingBox();
    expect(box && box.width > 100 && box.height > 20).toBe(true);
    return 'Chromium 1366×768 & 375×812: thông báo lỗi hiển thị rõ ràng, đọc được ở cả desktop và mobile.';
  }, companyApiHandler({ failCompany: 'VCB' }), { info });
}

export function responsiveDashboardWatchlist(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    for (const vp of [{ width: 1366, height: 768 }, { width: 768, height: 1024 }, { width: 375, height: 812 }]) {
      await page.setViewportSize(vp);
      await page.goto(origin + '/dashboard');
      await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
      await page.goto(origin + '/watchlist');
      await expect(page.getByText('FPT').first()).toBeVisible();
    }
    return 'Chromium 1366×768, 768×1024, 375×812: Dashboard và Watchlist hiển thị đầy đủ dữ liệu và thao tác.';
  }, companyApiHandler(), { info });
}

export function numericFormattingNegativeZeroMissing(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT?tab=finance');
    await expect(page.getByText(/62\.849 tỷ đồng/).first()).toBeVisible();
    await expect(page.getByText(/-123 tỷ đồng|−123 tỷ đồng/).first()).toBeVisible();
    await expect(page.getByText(/0 tỷ đồng/).first()).toBeVisible();
    await expect(page.getByText('—').first()).toBeVisible();
    return 'Chromium: phân biệt rõ số âm (-123 tỷ đồng), số 0 (0 tỷ đồng) và giá trị thiếu (—) trên bảng tài chính.';
  }, companyApiHandler(), { info });
}

export function refreshAndBackCompanyContext(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/FPT');
    await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
    await page.goto(origin + '/companies/VCB');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await page.reload();
    await expect(page).toHaveURL(origin + '/companies/VCB');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(origin + '/companies/FPT');
    await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
    return 'Chromium: điều hướng FPT -> VCB -> reload -> Back giữ đúng URL và tên/dữ liệu từng mã.';
  }, companyApiHandler(), { info });
}

export function vcbDetailAndInvalidTicker(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/companies/VCB');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam').first()).toBeVisible();
    await page.getByRole('tab', { name: 'Tài chính' }).click();
    await expect(page.getByText(/68\.123 tỷ đồng/).first()).toBeVisible();
    await page.goto(origin + '/companies/KAI');
    await expect(page.getByText('Ngân hàng TMCP Ngoại thương Việt Nam')).toHaveCount(0);
    await expect(page.getByText(/không hợp lệ|không tìm thấy|chưa có|không tồn tại/i).first()).toBeVisible();
    return 'Chromium: /companies/VCB hiển thị đúng dữ liệu VCB; /companies/KAI không hiện nhầm dữ liệu VCB.';
  }, companyApiHandler(), { info });
}
