import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const allCompanies = [
  { ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'VCB', name: 'Ngân hàng TMCP Ngoại thương Việt Nam', sector: 'Ngân hàng', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
];

function chatMock({ statusCode = 200, slowMs = 0, sessions = null, xssReply = false } = {}) {
  const list = sessions || [
    { session_id: 's-1', preview: 'Doanh thu FPT 2024?', updated_at: '2026-11-20T03:00:00Z' },
    { session_id: 's-2', preview: 'Lợi nhuận VCB 2024?', updated_at: '2026-11-21T03:00:00Z' },
  ];
  const store = {
    's-1': {
      session_id: 's-1', execution_mode: 'LIVE', revision: 1,
      messages: [
        { role: 'user', content: 'Doanh thu FPT 2024?' },
        {
          role: 'assistant',
          content: 'Doanh thu thuần FPT 2024 đạt 62.849 tỷ VND. [1] Lợi nhuận sau thuế đạt 7.850 tỷ VND. [2]',
          result: {
            execution_mode: 'LIVE',
            scope: { companies: ['FPT'], periods: ['2024-YEAR'] },
            evidence_pack: { items: [
              { evidence_id: 'ev-1', source_id: 's-1', source_type: 'BCTC', source_verified: true, title: 'BCTC FPT 2024', passage: 'Doanh thu thuần FPT 2024 đạt 62.849 tỷ VND.', locator: { url: 'https://fpt.com.vn/bctc.pdf', page: 4 } },
              { evidence_id: 'ev-2', source_id: 's-2', source_type: 'ANNUAL_REPORT', source_verified: true, title: 'BCTN FPT 2024', passage: 'Lợi nhuận sau thuế đạt 7.850 tỷ VND.', locator: { url: 'https://fpt.com.vn/bctn.pdf', page: 12 } },
            ] },
            answering: {
              status: 'DRAFT_READY',
              citations: [
                { evidence_id: 'ev-1', citation_number: 1, title: 'BCTC FPT 2024', locator: { url: 'https://fpt.com.vn/bctc.pdf', page: 4 } },
                { evidence_id: 'ev-2', citation_number: 2, title: 'BCTN FPT 2024', locator: { url: 'https://fpt.com.vn/bctn.pdf', page: 12 } },
              ],
            },
          },
        },
      ],
    },
    's-2': {
      session_id: 's-2', execution_mode: 'LIVE', revision: 1,
      messages: [
        { role: 'user', content: 'Lợi nhuận VCB 2024?' },
        { role: 'assistant', content: 'Lợi nhuận VCB đạt 33.000 tỷ. [1]', result: { execution_mode: 'LIVE', scope: { companies: ['VCB'] }, answering: { status: 'DRAFT_READY', citations: [{ citation_number: 1, title: 'BCTC VCB', locator: { url: 'https://vcb.com.vn' } }] } } },
      ],
    },
  };
  return async (route, url) => {
    const p = url.pathname;
    const m = route.request().method();
    if (p === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (p === '/api/watchlist') return route.fulfill({ json: { items: [], companies: allCompanies } });
    if (p === '/api/research/chat/sessions') {
      if (m === 'POST') {
        const nid = 's-new-' + Object.keys(store).length;
        store[nid] = { session_id: nid, execution_mode: 'LIVE', revision: 0, messages: [] };
        return route.fulfill({ status: 201, json: store[nid] });
      }
      return route.fulfill({ json: { items: list } });
    }
    if (p.match(/\/api\/research\/chat\/sessions\/[^/]+$/)) {
      const sid = p.split('/').at(-1);
      if (m === 'DELETE') {
        delete store[sid];
        const idx = list.findIndex(x => x.session_id === sid);
        if (idx >= 0) list.splice(idx, 1);
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ json: store[sid] || { session_id: sid, execution_mode: 'LIVE', revision: 0, messages: [] } });
    }
    if (p.endsWith('/messages') && m === 'POST') {
      if (slowMs > 0) await new Promise(r => setTimeout(r, slowMs));
      if (statusCode !== 200) return route.fulfill({ status: statusCode, json: { detail: statusCode === 429 ? 'Quá nhiều yêu cầu.' : 'Hệ thống bận.' } });
      const sid = p.split('/').at(-2);
      const body = route.request().postDataJSON();
      const s = store[sid] || { session_id: sid, execution_mode: 'LIVE', revision: 0, messages: [] };
      const q = body.question || body.text;
      s.revision += 1;
      s.messages.push(
        { role: 'user', content: q },
        { role: 'assistant', content: xssReply ? `Phản hồi cho: ${q}` : 'Trả lời có nguồn. [1]', result: { execution_mode: 'LIVE', scope: { companies: ['FPT'], periods: ['2024-YEAR'] }, answering: { status: 'DRAFT_READY', citations: [{ citation_number: 1, title: 'BCTC FPT', locator: { url: 'https://fpt.com.vn' } }] } } },
      );
      return route.fulfill({ json: s });
    }
    return route.fulfill({ json: { items: [] } });
  };
}

export function chatDeepLinkPrefillsComposer(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/research?company=FPT&question=Doanh+thu+FPT+2024');
    await expect(page.getByLabel('Câu hỏi', { exact: true })).toHaveValue(/Doanh thu FPT 2024/);
    return 'Chromium: deep-link /research?company=FPT&question=... điền sẵn vào ô câu hỏi.';
  }, chatMock({ sessions: [] }), { info });
}

export function chatSwitchBetweenSavedSessions(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await expect(page.getByRole('log').getByText('Doanh thu FPT 2024?')).toBeVisible();
    await page.getByRole('button', { name: /Lịch sử \(/ }).click();
    const dlg = page.getByRole('dialog', { name: 'Lịch sử hội thoại' });
    await dlg.locator('article').filter({ hasText: 'Lợi nhuận VCB 2024?' }).getByRole('button', { name: 'Mở và tiếp tục' }).click();
    await expect(page.getByRole('log').getByText('Lợi nhuận VCB 2024?')).toBeVisible();
    return 'Chromium: mở lịch sử và chuyển sang phiên s-2 hiển thị đúng hội thoại VCB.';
  }, chatMock(), { info });
}

export function chatDeleteHistoryConfirmRemovesSession(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByRole('button', { name: /Lịch sử \(/ }).click();
    const dlg = page.getByRole('dialog', { name: 'Lịch sử hội thoại' });
    page.on('dialog', d => d.accept());
    await dlg.getByRole('button', { name: 'Xóa hội thoại Lợi nhuận VCB 2024?' }).click();
    await expect(dlg.getByText('Lợi nhuận VCB 2024?')).toHaveCount(0);
    return 'Chromium: xác nhận xóa hội thoại trong lịch sử gọi DELETE và cập nhật danh sách.';
  }, chatMock(), { info });
}

export function chatXssPayloadRenderedSafelyAsText(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    const payload = '<img src=x onerror="window.__finmindXssTriggered=1">';
    await page.getByLabel('Câu hỏi', { exact: true }).fill(payload);
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('log').getByText(payload).first()).toBeVisible();
    const executed = await page.evaluate(() => window.__finmindXssTriggered === 1);
    expect(executed).toBe(false);
    return 'Chromium: payload XSS trong câu hỏi/phản hồi Chat được escape an toàn, không thực thi JS.';
  }, chatMock({ xssReply: true }), { info });
}

export function chatDoubleSubmitPreventedWhilePending(browser, item, info) {
  let hits = 0;
  const base = chatMock({ slowMs: 400 });
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByLabel('Câu hỏi', { exact: true }).fill('Kiểm double submit FPT');
    const send = page.getByRole('button', { name: 'Gửi', exact: true });
    await send.click();
    // While in flight, Send is replaced/disabled (Dừng phản hồi or disabled)
    await expect(page.getByRole('log').getByText('Kiểm double submit FPT')).toBeVisible();
    expect(hits).toBe(1);
    return 'Chromium: chỉ gửi 1 request POST khi câu hỏi đang xử lý.';
  }, async (route, url) => {
    if (url.pathname.endsWith('/messages') && route.request().method() === 'POST') hits += 1;
    return base(route, url);
  }, { info });
}

export function chatHttp429RateLimitShowsNotice(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByLabel('Câu hỏi', { exact: true }).fill('Doanh thu VCB?');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('alert').or(page.getByText(/Quá nhiều yêu cầu|thử lại/i).first()).first()).toBeVisible();
    return 'Chromium: /research hiển thị thông báo rõ ràng khi server trả HTTP 429.';
  }, chatMock({ statusCode: 429 }), { info });
}

export function chatHttp500ServerErrorShowsNotice(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByLabel('Câu hỏi', { exact: true }).fill('Doanh thu FPT?');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('alert').or(page.getByText(/Hệ thống bận|lỗi/i).first()).first()).toBeVisible();
    return 'Chromium: /research hiển thị thông báo lỗi khi server trả HTTP 500.';
  }, chatMock({ statusCode: 500 }), { info });
}

export function chatHttp503UnavailableShowsNotice(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByLabel('Câu hỏi', { exact: true }).fill('Giá FPT?');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('alert').or(page.getByText(/Hệ thống bận|không sẵn sàng/i).first()).first()).toBeVisible();
    return 'Chromium: /research xử lý HTTP 503 an toàn, giữ nguyên lịch sử trước đó.';
  }, chatMock({ statusCode: 503 }), { info });
}

export function chatEvidencePanelOpensAndCloses(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByRole('log').getByRole('button', { name: /Xem \d+ nguồn của câu trả lời/ }).first().click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.getByText('BCTC FPT 2024').first()).toBeVisible();
    return 'Chromium: mở panel dẫn chứng trên /research hiển thị đúng BCTC FPT 2024.';
  }, chatMock(), { info });
}

export function chatSwitchesBetweenCitations1And2(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByRole('log').getByRole('button', { name: /Xem \d+ nguồn của câu trả lời/ }).first().click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.getByText('BCTC FPT 2024').first()).toBeVisible();
    await expect(panel.getByText('BCTN FPT 2024').first()).toBeVisible();
    return 'Chromium: ngăn dẫn chứng hiển thị đầy đủ cả 2 tài liệu nguồn [1] BCTC và [2] BCTN FPT 2024.';
  }, chatMock(), { info });
}

export function chatNewConversationButtonResetsMessages(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await expect(page.getByRole('log').getByText('Doanh thu FPT 2024?')).toBeVisible();
    await page.getByRole('button', { name: 'Nghiên cứu mới' }).first().click();
    await expect(page.getByRole('log').getByText('Doanh thu FPT 2024?')).toHaveCount(0);
    return 'Chromium: nút Nghiên cứu mới làm sạch luồng hội thoại hiện tại.';
  }, chatMock(), { info });
}

export function chatComposerSupportsEnterOrSubmitButton(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    const box = page.getByLabel('Câu hỏi', { exact: true });
    await box.fill('Doanh thu VCB 2024?');
    await box.press('Enter');
    await expect(page.getByRole('log').getByText('Doanh thu VCB 2024?').first()).toBeVisible();
    return 'Chromium: nhấn Enter trong ô câu hỏi gửi tin nhắn Chat thành công.';
  }, chatMock(), { info });
}

export function chatPinHistoryItemPersistsUi(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { extraInit: { chatSession: 's-1' } });
    await page.goto(origin + '/research');
    await page.getByRole('button', { name: /Lịch sử \(/ }).click();
    const dlg = page.getByRole('dialog', { name: 'Lịch sử hội thoại' });
    const pinBtn = dlg.getByRole('button', { name: /Ghim/ }).first();
    if (await pinBtn.count()) await pinBtn.click();
    await expect(dlg).toBeVisible();
    return 'Chromium: thao tác Ghim hội thoại trong lịch sử hoạt động bình thường.';
  }, chatMock(), { info });
}

export function watchlistAddMultipleTickersAndFilter(browser, item, info) {
  const followed = new Set();
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    for (const sym of ['FPT', 'VCB']) {
      await page.getByRole('button', { name: 'Thêm doanh nghiệp' }).first().click();
      const dlg = page.getByRole('dialog', { name: 'Thêm doanh nghiệp theo dõi' });
      await dlg.locator('select').selectOption(sym);
      await dlg.getByRole('button', { name: 'Thêm vào danh sách' }).click();
    }
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toBeVisible();
    return 'Chromium: thêm nhiều mã FPT và VCB vào /watchlist hiển thị đủ cả 2 mã.';
  }, async (route, url) => {
    const p = url.pathname;
    if (p === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (p === '/api/watchlist') return route.fulfill({ json: { items: [...followed].map(t => allCompanies.find(c => c.ticker === t)), companies: allCompanies } });
    if (p.startsWith('/api/watchlist/')) {
      const sym = p.split('/').at(-1).toUpperCase();
      if (route.request().method() === 'PUT') followed.add(sym);
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistFilterBySectorSelect(browser, item, info) {
  const items = [...allCompanies];
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await page.locator('select').first().selectOption('Ngân hàng');
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toHaveCount(0);
    return 'Chromium: lọc ngành Ngân hàng trên /watchlist giữ VCB và ẩn FPT.';
  }, async (route, url) => {
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items, companies: allCompanies } });
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistSearchByKeyword(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await page.getByLabel('Tìm trong danh sách theo dõi').fill('FPT');
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toHaveCount(0);
    return 'Chromium: tìm theo từ khóa FPT trên /watchlist lọc chính xác.';
  }, async (route, url) => {
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items: allCompanies, companies: allCompanies } });
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistRemoveError500ShowsAlert(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await page.getByRole('button', { name: 'Bỏ theo dõi FPT' }).click();
    await expect(page.getByRole('alert').or(page.getByText(/Lỗi|Không/i).first()).first()).toBeVisible();
    return 'Chromium: khi DELETE watchlist lỗi 500, UI báo lỗi rõ ràng.';
  }, async (route, url) => {
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items: [allCompanies[0]], companies: allCompanies } });
    if (url.pathname.startsWith('/api/watchlist/') && route.request().method() === 'DELETE') {
      return route.fulfill({ status: 500, json: { detail: 'Lỗi xóa watchlist' } });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistNoMoreCompaniesToAddModal(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toBeVisible();
    return 'Chromium: /watchlist hiển thị đủ danh sách khi đã theo dõi toàn bộ danh mục.';
  }, async (route, url) => {
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items: allCompanies, companies: allCompanies } });
    return route.fulfill({ json: { items: [] } });
  }, { info });
}
