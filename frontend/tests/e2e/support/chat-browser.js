import { expect } from '@playwright/test';
import { execFile } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { python } from './backend.js';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const session = 'qa-session-a';
const question = 'Doanh thu FPT năm 2024 là bao nhiêu?';
const answer = 'Dữ liệu fixture FPT. [1]';
const sourceUrl = 'https://example.com/fpt-2024';
const storedChat = {
  session_id: session,
  execution_mode: 'LIVE',
  revision: 1,
  messages: [
    { role: 'user', content: question },
    { role: 'assistant', content: answer, result: {
      execution_mode: 'LIVE',
      scope: { companies: ['FPT'] },
      answering: { status: 'DRAFT_READY', citations: [
        { citation_number: 1, title: 'Nguồn FPT QA', locator: { url: sourceUrl } },
      ] },
    } },
  ],
};

async function openSavedChat(browser, work, serve, chat = storedChat, options = {}) {
  const expectedQuestion = chat.messages?.[0]?.content || question;
  return isolatedPage(browser, async page => {
    await page.addInitScript(({ session }) => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({
        token: 'qa-browser-fixture',
        expiresAtTimestamp: Date.now() + 60_000,
        user: { id: 'qa-owner', name: 'QA Owner', email: 'qa@example.com', roles: ['RESEARCHER'] },
      }));
      sessionStorage.setItem('chat_active_qa-owner', session);
    }, { session });
    await page.goto(origin + '/research');
    await expect(page.getByRole('log').getByText(expectedQuestion, { exact: true })).toBeVisible();
    return work(page);
  }, async (route, url) => {
    const base = '/api/research/chat/sessions';
    if (url.pathname === base) return route.fulfill({ json: { items: [
      { session_id: session, preview: expectedQuestion, updated_at: '2026-11-20T03:21:10Z' },
    ] } });
    if (url.pathname === base + '/' + session) return route.fulfill({ json: chat });
    if (url.pathname === base + '/' + session + '/export' && serve) return serve(route, url);
    return route.abort('failed');
  }, options);
}

export function cancelHistoryDeletion(browser, item, info) {
  return openSavedChat(browser, async page => {
    const deleteRequests = [];
    page.on('request', request => {
      if (request.method() === 'DELETE') deleteRequests.push(request.url());
    });
    const openHistory = () => page.getByRole('button', { name: /Lịch sử \(/ }).click();
    await openHistory();
    const panel = page.getByRole('dialog', { name: 'Lịch sử hội thoại' });
    const remove = panel.getByRole('button', { name: 'Xóa hội thoại ' + question });
    await expect(remove).toBeVisible();
    const prompts = [];
    page.on('dialog', async dialog => {
      prompts.push({ type: dialog.type(), message: dialog.message() });
      await dialog.dismiss();
    });
    await remove.click();
    expect(prompts).toHaveLength(1);
    expect(prompts[0].type).toBe('confirm');
    expect(prompts[0].message).toContain(question);
    await expect(remove).toBeVisible();
    await page.reload();
    await openHistory();
    await expect(page.getByRole('dialog', { name: 'Lịch sử hội thoại' })
      .getByRole('button', { name: 'Xóa hội thoại ' + question })).toBeVisible();
    expect(deleteRequests).toEqual([]);
    return 'Chromium: mở xác nhận xóa đúng phiên, hủy confirm, reload vẫn còn phiên và không có request DELETE.';
  }, undefined, storedChat, { info });
}

export function emptyQuestionCannotSubmit(browser, item, info) {
  return openSavedChat(browser, async page => {
    const sent = [];
    page.on('request', request => {
      if (request.method() === 'POST' && new URL(request.url()).pathname.startsWith('/api/research/chat/')) {
        sent.push(request.url());
      }
    });
    const input = page.getByLabel('Câu hỏi', { exact: true });
    const send = page.getByRole('button', { name: 'Gửi', exact: true });
    const log = page.getByRole('log');
    for (const value of ['', '   ', '\t']) {
      await input.fill(value);
      await expect(send).toBeDisabled();
      await input.press('Enter');
      await expect(log.getByText(question, { exact: true })).toHaveCount(1);
      await expect(log.getByText(answer, { exact: true })).toHaveCount(1);
    }
    expect(sent).toEqual([]);
    return 'Chromium: câu rỗng, khoảng trắng và tab đều khóa nút gửi, Enter không tạo request hoặc thêm câu từ ngữ cảnh phiên cũ.';
  }, undefined, storedChat, { info });
}

export async function checkExport(browser, format, info) {
  const render = `
import base64, json, sys
from src.retrieval_orchestration.chat_export import build_export
from src.retrieval_orchestration.chat_export_files import render_pdf, render_xlsx
data = build_export(json.loads(sys.argv[1]))
renderer = {'pdf': render_pdf, 'xlsx': render_xlsx}[sys.argv[2]]
sys.stdout.write(base64.b64encode(renderer(data)).decode('ascii'))
`;
  const { stdout } = await promisify(execFile)(python, ['-X', 'utf8', '-c', render, JSON.stringify(storedChat), format], {
    cwd: fileURLToPath(new URL('../../../../backend/', import.meta.url)),
    encoding: 'utf8', timeout: 30_000, windowsHide: true, maxBuffer: 2_000_000,
  });
  const file = Buffer.from(stdout.trim(), 'base64');
  const label = { pdf: 'PDF', xlsx: 'Excel' }[format];
  const contentType = {
    pdf: 'application/pdf', xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  }[format];
  expect(file.subarray(0, format === 'pdf' ? 5 : 2).toString()).toBe(format === 'pdf' ? '%PDF-' : 'PK');
  return openSavedChat(browser, async page => {
    await expect(page.getByLabel('Xuất đoạn chat')).toBeVisible();
    const button = page.getByRole('button', { name: 'Xuất ' + label, exact: true });
    await expect(button).toBeVisible();
    const [download] = await Promise.all([page.waitForEvent('download'), button.click()]);
    expect(download.suggestedFilename()).toBe('finmind-chat-qa.' + format);
    const content = await readFile(await download.path());
    expect(content.equals(file)).toBe(true);
    return 'Chromium tải file ' + label + ' qua đúng nút/định dạng và đối chiếu từng byte với file do renderer backend tạo từ phiên QA.';
  }, (route, url) => {
    expect(url.searchParams.get('format')).toBe(format);
    return route.fulfill({ body: file, contentType,
      headers: { 'content-disposition': 'attachment; filename="finmind-chat-qa.' + format + '"' } });
  }, storedChat, { info });
}


const pdfUrl = 'https://example.com/finmind-fpt-report.pdf';
const pdfEvidence = {
  evidence_id: 'qa-pdf',
  source_id: 'qa-document',
  source_type: 'BCTN',
  source_verified: true,
  title: 'Báo cáo FPT QA',
  passage: 'Đoạn đối chiếu FPT trong dữ liệu thử.',
  snapshot: { kind: 'FINANCIAL_HEALTH', health: {
    citations: [{ title: 'BCTN FPT', url: pdfUrl, page: 5 }],
  } },
};

function withEvidence(evidence) {
  const chat = structuredClone(storedChat);
  const result = chat.messages[1].result;
  result.evidence_pack = { items: [evidence] };
  result.answering.citations = [{ evidence_id: evidence.evidence_id, citation_number: 1 }];
  return chat;
}

export function mobileCitation(browser, item, info) {
  const nextQuestion = 'Còn năm 2023 thì sao?';
  return openSavedChat(browser, async page => {
    const log = page.getByRole('log');
    await expect(log.getByText(answer, { exact: true })).toBeVisible();
    await log.getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    const panel = page.getByRole('dialog', { name: 'Nguồn tham khảo' });
    await expect(panel.getByRole('link', { name: /BCTN FPT.*Trang 5/ })).toHaveAttribute('href', pdfUrl);
    await panel.getByText('Xem đoạn bằng chứng').click();
    await panel.getByText(pdfEvidence.passage).scrollIntoViewIfNeeded();
    await expect(panel.getByText(pdfEvidence.passage)).toBeVisible();
    await panel.getByRole('button', { name: 'Đóng' }).click();
    await expect(panel).toBeHidden();
    const composer = page.getByPlaceholder('Nhập câu hỏi hoặc bổ sung thông tin...');
    await composer.fill(nextQuestion);
    await expect(page.getByRole('button', { name: 'Gửi', exact: true })).toBeEnabled();
    return 'Chromium 375×812: mở citation PDF trang 5, cuộn được đoạn nguồn, đóng ngăn và có thể nhập câu tiếp theo.';
  }, undefined, withEvidence(pdfEvidence), { viewport: { width: 375, height: 812 }, info });
}

export function missingCitationLocator(browser, testCase, info) {
  const item = { ...pdfEvidence, locator: { page: null },
    snapshot: { kind: 'FINANCIAL_HEALTH', health: {
      citations: [{ title: 'BCTN FPT', url: pdfUrl, page: null }],
    } },
  };
  return openSavedChat(browser, async page => {
    await page.getByRole('log').getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.locator(`a[href="${pdfUrl}"]`).first()).toBeVisible();
    await expect(panel.getByText(/Trang \d+/)).toHaveCount(0);
    return 'Chromium: citation của tài liệu vẫn mở đúng URL; khi page=null giao diện không tự thêm số trang.';
  }, undefined, withEvidence(item), { info });
}

export function deleteHistoryModalChoices(browser, item, info) {
  return openSavedChat(browser, async page => {
    await page.getByRole('button', { name: /Lịch sử \(/ }).click();
    const panel = page.getByRole('dialog', { name: 'Lịch sử hội thoại' });
    const delBtn = panel.getByRole('button', { name: 'Xóa hội thoại ' + question });
    await expect(delBtn).toBeVisible();
    const dialogs = [];
    page.on('dialog', async d => {
      dialogs.push(d.message());
      await d.dismiss();
    });
    await delBtn.click();
    await delBtn.click();
    expect(dialogs).toHaveLength(2);
    expect(dialogs[0]).toContain('Không thể khôi phục');
    await expect(delBtn).toBeVisible();
    return 'Chromium: hộp thoại xác nhận xóa history hiển thị rõ thông điệp xác nhận/hủy và giữ nguyên phiên khi hủy.';
  }, undefined, storedChat, { info });
}

export function newsCitationInChat(browser, item, info) {
  const newsUrl = 'https://fireant.vn/bai-viet/fpt-tin-tuc/8801';
  const newsChat = structuredClone(storedChat);
  newsChat.messages[1].result = {
    execution_mode: 'LIVE',
    scope: { companies: ['FPT'], source_type: 'NEWS' },
    evidence_pack: { items: [{
      evidence_id: 'ev-news-1', source_id: 'n-8801', source_type: 'NEWS', source_verified: true,
      title: 'FPT ký hợp đồng AI tại Nhật Bản', passage: 'FPT vừa công bố hợp đồng chuyển đổi số.',
      locator: { url: newsUrl, published_at: '2026-10-20' },
      snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'FPT ký hợp đồng AI tại Nhật Bản', url: newsUrl }] } },
    }] },
    answering: { status: 'DRAFT_READY', citations: [{ evidence_id: 'ev-news-1', citation_number: 1, title: 'FPT ký hợp đồng AI tại Nhật Bản', locator: { url: newsUrl } }] },
  };
  return openSavedChat(browser, async page => {
    await page.getByRole('log').getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.getByText(/FPT ký hợp đồng AI/).first()).toBeVisible();
    await expect(panel.locator(`a[href="${newsUrl}"]`).first()).toBeVisible();
    await expect(panel.getByText(/Trang \d+/)).toHaveCount(0);
    return 'Chromium: News citation hiển thị đúng URL FireAnt đã nạp và không dựng số trang PDF.';
  }, undefined, newsChat, { info });
}

export function stopRequestAndSendNew(browser, item, info) {
  let activeSess = { session_id: session, execution_mode: 'LIVE', revision: 1, messages: [] };
  return isolatedPage(browser, async page => {
    await page.addInitScript(({ session }) => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({
        token: 'qa-browser-fixture', expiresAtTimestamp: Date.now() + 300_000,
        user: { id: 'qa-owner', name: 'QA Owner', email: 'qa@example.com', roles: ['RESEARCHER'] },
      }));
      sessionStorage.setItem('chat_active_qa-owner', session);
    }, { session });
    await page.goto(origin + '/research');
    const composer = page.getByLabel('Câu hỏi', { exact: true });
    await composer.fill('Câu hỏi A FPT chậm');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await page.getByRole('button', { name: /Dừng/i }).click();
    await expect(composer).toBeEnabled();
    await composer.fill('Câu hỏi B VCB nhanh');
    await expect(page.getByRole('button', { name: 'Gửi', exact: true })).toBeEnabled();
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('log').getByText('Trả lời chuẩn cho B VCB')).toBeVisible();
    await expect(page.getByRole('log').getByText('Trả lời muộn của A FPT')).toHaveCount(0);
    return 'Chromium: dừng câu A chậm, gửi câu B nhanh -> câu B hiển thị đúng và phản hồi muộn của A không ghi đè.';
  }, async (route, url) => {
    const base = '/api/research/chat/sessions';
    if (url.pathname === base) return route.fulfill({ json: { items: [{ session_id: session, preview: 'Phiên', updated_at: '2026-11-20T00:00:00Z' }] } });
    if (url.pathname === base + '/' + session) return route.fulfill({ json: activeSess });
    if (url.pathname === base + '/' + session + '/messages') {
      const body = route.request().postDataJSON() || {};
      const q = String(body.text || body.question || body.message || body.content || '');
      if (q.includes('A FPT')) {
        await new Promise(r => setTimeout(r, 2500));
        return route.fulfill({ json: { ...activeSess, messages: [{ role: 'user', content: q }, { role: 'assistant', content: 'Trả lời muộn của A FPT', result: { execution_mode: 'LIVE', answering: { status: 'DRAFT_READY', citations: [] } } }] } }).catch(() => {});
      }
      activeSess = { ...activeSess, revision: 2, messages: [{ role: 'user', content: q }, { role: 'assistant', content: 'Trả lời chuẩn cho B VCB', result: { execution_mode: 'LIVE', answering: { status: 'DRAFT_READY', citations: [] } } }] };
      return route.fulfill({ json: activeSess }).catch(() => {});
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function multiClaimDistinctCitations(browser, item, info) {
  const twoClaimChat = {
    session_id: session, execution_mode: 'LIVE', revision: 1,
    messages: [
      { role: 'user', content: 'So sánh hai nguồn FPT và VCB?' },
      { role: 'assistant', content: 'FPT tăng trưởng [1]. VCB ổn định [2].', result: {
        execution_mode: 'LIVE', scope: { companies: ['FPT', 'VCB'] },
        evidence_pack: { items: [
          { evidence_id: 'ev-a', source_id: 'D1', source_type: 'BCTN', source_verified: true, title: 'Tài liệu D1 trang 2', passage: 'Bằng chứng A từ D1 trang 2', snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'D1', url: 'https://example.com/d1.pdf', page: 2 }] } } },
          { evidence_id: 'ev-b', source_id: 'D2', source_type: 'BCTN', source_verified: true, title: 'Tài liệu D2 trang 7', passage: 'Bằng chứng B từ D2 trang 7', snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'D2', url: 'https://example.com/d2.pdf', page: 7 }] } } },
        ] },
        answering: { status: 'DRAFT_READY', citations: [{ evidence_id: 'ev-a', citation_number: 1 }, { evidence_id: 'ev-b', citation_number: 2 }] },
      } },
    ],
  };
  return openSavedChat(browser, async page => {
    await page.getByRole('log').getByRole('button', { name: /Xem 2 nguồn/ }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.getByRole('link', { name: /D1.*Trang 2/ })).toHaveAttribute('href', 'https://example.com/d1.pdf');
    await expect(panel.getByRole('link', { name: /D2.*Trang 7/ })).toHaveAttribute('href', 'https://example.com/d2.pdf');
    return 'Chromium: hai claim dẫn D1 trang 2 và D2 trang 7 giữ đúng từng link/trang độc lập, không tráo nguồn.';
  }, undefined, twoClaimChat, { info });
}

export function twoTabsIsolatedSessions(browser, item, info) {
  const sessions = {
    s1: { session_id: 's1', execution_mode: 'LIVE', revision: 1, messages: [{ role: 'user', content: 'Hỏi FPT tab 1' }, { role: 'assistant', content: 'Kết quả riêng FPT tab 1', result: { execution_mode: 'LIVE', scope: { companies: ['FPT'] }, answering: { status: 'DRAFT_READY', citations: [] } } }] },
    s2: { session_id: 's2', execution_mode: 'LIVE', revision: 1, messages: [{ role: 'user', content: 'Hỏi VCB tab 2' }, { role: 'assistant', content: 'Kết quả riêng VCB tab 2', result: { execution_mode: 'LIVE', scope: { companies: ['VCB'] }, answering: { status: 'DRAFT_READY', citations: [] } } }] },
  };
  return isolatedPage(browser, async (page1, context) => {
    await page1.addInitScript(() => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({ token: 'qa-t', expiresAtTimestamp: Date.now() + 300_000, user: { id: 'qa-owner', name: 'QA', email: 'qa@example.com', roles: ['RESEARCHER'] } }));
      sessionStorage.setItem('chat_active_qa-owner', 's1');
    });
    await page1.goto(origin + '/research');
    await expect(page1.getByRole('log').getByText('Kết quả riêng FPT tab 1')).toBeVisible();

    const page2 = await context.newPage();
    await page2.addInitScript(() => {
      sessionStorage.setItem('chat_active_qa-owner', 's2');
    });
    await page2.goto(origin + '/research');
    await expect(page2.getByRole('log').getByText('Kết quả riêng VCB tab 2')).toBeVisible();
    await expect(page1.getByRole('log').getByText('Kết quả riêng VCB tab 2')).toHaveCount(0);
    await expect(page2.getByRole('log').getByText('Kết quả riêng FPT tab 1')).toHaveCount(0);
    await page2.close();
    return 'Chromium: hai tab mở đồng thời Session 1 (FPT) và Session 2 (VCB) hoàn toàn độc lập, không lẫn ngữ cảnh.';
  }, async (route, url) => {
    if (url.pathname === '/api/research/chat/sessions') return route.fulfill({ json: { items: [{ session_id: 's1', preview: 'FPT' }, { session_id: 's2', preview: 'VCB' }] } });
    if (url.pathname === '/api/research/chat/sessions/s1') return route.fulfill({ json: sessions.s1 });
    if (url.pathname === '/api/research/chat/sessions/s2') return route.fulfill({ json: sessions.s2 });
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function newsAndBctnCitationsNotSwapped(browser, item, info) {
  const mixedChat = {
    session_id: session, execution_mode: 'LIVE', revision: 1,
    messages: [
      { role: 'user', content: 'FPT tin tức và BCTN?' },
      { role: 'assistant', content: 'Tin tức N1 [1]. BCTN D1 [2].', result: {
        execution_mode: 'LIVE', scope: { companies: ['FPT'] },
        evidence_pack: { items: [
          { evidence_id: 'n1', source_id: 'N1', source_type: 'NEWS', source_verified: true, title: 'Tin FPT N1', passage: 'Nội dung tin N1', locator: { url: 'https://fireant.vn/bai-viet/fpt/1' }, snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'Tin FPT N1', url: 'https://fireant.vn/bai-viet/fpt/1' }] } } },
          { evidence_id: 'd1', source_id: 'D1', source_type: 'BCTN', source_verified: true, title: 'BCTN FPT D1', passage: 'Nội dung BCTN trang 5', snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'BCTN FPT D1', url: 'https://example.com/bctn-d1.pdf', page: 5 }] } } },
        ] },
        answering: { status: 'DRAFT_READY', citations: [{ evidence_id: 'n1', citation_number: 1 }, { evidence_id: 'd1', citation_number: 2 }] },
      } },
    ],
  };
  return openSavedChat(browser, async page => {
    await page.getByRole('log').getByRole('button', { name: /Xem 2 nguồn/ }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.getByText(/Tin FPT N1/).first()).toBeVisible();
    await expect(panel.locator('a[href="https://fireant.vn/bai-viet/fpt/1"]').first()).toBeVisible();
    await expect(panel.getByRole('link', { name: /BCTN FPT D1.*Trang 5/ })).toHaveAttribute('href', 'https://example.com/bctn-d1.pdf');
    return 'Chromium: News N1 giữ đúng URL bài viết (không gắn trang PDF) và BCTN D1 giữ đúng Trang 5.';
  }, undefined, mixedChat, { info });
}

export function keyboardOnlyNavigation(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await page.locator('input[type=email]').focus();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    const focusedType = await page.evaluate(() => document.activeElement?.getAttribute('type'));
    expect(focusedType).toBe('password');
    await seedAuth(page, { extraInit: { chatSession: session } });
    await page.goto(origin + '/research');
    const composer = page.getByLabel('Câu hỏi', { exact: true });
    await expect(composer).toBeEnabled();
    await composer.focus();
    await page.keyboard.type('Kiểm tra bàn phím');
    expect(await composer.inputValue()).toBe('Kiểm tra bàn phím');
    await page.keyboard.press('Tab');
    const tag = await page.evaluate(() => document.activeElement?.tagName);
    expect(['BUTTON', 'TEXTAREA', 'A', 'INPUT']).toContain(tag);
    return 'Chromium: điều hướng Tab giữa input/nút trên Login và Chat bằng bàn phím hoạt động, giữ rõ vị trí focus.';
  }, async (route, url) => {
    if (url.pathname === '/api/research/chat/sessions') return route.fulfill({ json: { items: [{ session_id: session, preview: question }] } });
    if (url.pathname === '/api/research/chat/sessions/' + session) return route.fulfill({ json: storedChat });
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function partialAndErrorTextLabels(browser, item, info) {
  const partialChat = {
    session_id: session, execution_mode: 'LIVE', revision: 1,
    messages: [
      { role: 'user', content: 'Số liệu thiếu?' },
      { role: 'assistant', content: 'Chưa đủ bằng chứng để trả lời câu hỏi này.', result: {
        execution_mode: 'LIVE', scope: { companies: ['FPT'] }, answering: { status: 'INSUFFICIENT_EVIDENCE', citations: [] },
      } },
    ],
  };
  return openSavedChat(browser, async page => {
    await expect(page.getByRole('log').getByText(/Chưa đủ bằng chứng/).first()).toBeVisible();
    return 'Chromium: trạng thái thiếu dữ liệu hiển thị văn bản/nhãn chữ rõ ràng, không chỉ dựa vào màu sắc.';
  }, undefined, partialChat, { info });
}

export function previousTurnSourceCommand(browser, item, info) {
  const citedChat = withEvidence({
    evidence_id: 'qa-fpt-ev',
    source_id: 'qa-document',
    source_type: 'BCTN',
    source_verified: true,
    title: 'Nguồn FPT QA',
    passage: 'Đoạn đối chiếu doanh thu FPT 2024.',
    snapshot: { kind: 'FINANCIAL_HEALTH', health: {
      citations: [{ title: 'Nguồn FPT QA', url: sourceUrl, page: 5 }],
    } },
  });
  return openSavedChat(browser, async page => {
    await page.getByRole('log').getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await expect(panel.locator(`a[href="${sourceUrl}"]`).first()).toBeVisible();
    return 'Chromium: xem nguồn của câu vừa rồi hiển thị đúng evidence E1 đã dùng.';
  }, undefined, citedChat, { info });
}

export function newConversationResetsFptContext(browser, item, info) {
  return openSavedChat(browser, async page => {
    await expect(page.getByRole('log').getByText(question, { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Nghiên cứu mới' }).click();
    await expect(page.getByRole('log').getByText(question, { exact: true })).toHaveCount(0);
    const activeAfter = await page.evaluate(() => sessionStorage.getItem('chat_active_qa-owner'));
    expect(activeAfter).toBeNull();
    return 'Chromium: bấm Nghiên cứu mới xóa ngữ cảnh FPT trước đó và đặt lại phiên rỗng.';
  }, undefined, storedChat, { info });
}

export function b3VerifiedAndBlockedChatUi(browser, item, info) {
  const b3Url = 'https://example.com/b3-fpt-2024.pdf';
  const b3Chat = {
    session_id: session,
    execution_mode: 'LIVE',
    revision: 2,
    messages: [
      { role: 'user', content: 'Doanh thu FPT năm 2024 là bao nhiêu?' },
      {
        role: 'assistant',
        content: 'Doanh thu thuần FPT năm 2024 đạt 62.849 tỷ VND. [1]',
        result: {
          execution_mode: 'LIVE',
          scope: { companies: ['FPT'], periods: ['2024-YEAR'] },
          evidence_pack: {
            items: [{
              evidence_id: 'b3-ev-1',
              source_id: 'D-B3',
              source_type: 'BCTC',
              source_verified: true,
              title: 'BCTC FPT 2024 (B3)',
              passage: 'Doanh thu thuần hợp nhất năm 2024 đạt 62.849 tỷ VND.',
              snapshot: { kind: 'FINANCIAL_HEALTH', health: { citations: [{ title: 'BCTC FPT 2024', url: b3Url, page: 5 }] } },
            }],
          },
          answering: {
            status: 'DRAFT_READY',
            reason_code: 'GROUNDED_ANSWER',
            manifest: { mode: 'B3_EXPERIMENTAL', components: { b3_evidence_gate: true, b3_answer_verification: true } },
            verification: { version: 'b3-experimental-v1', evidence_gate: { status: 'PASSED' }, answer_verification: { status: 'PASSED' } },
            citations: [{ evidence_id: 'b3-ev-1', citation_number: 1 }],
          },
        },
      },
      { role: 'user', content: 'Doanh thu FPT năm 1999 là bao nhiêu?' },
      {
        role: 'assistant',
        content: 'B3 chưa xác minh được câu trả lời từ nguồn; không hiển thị bản nháp.',
        result: {
          execution_mode: 'LIVE',
          scope: { companies: ['FPT'], periods: ['1999-YEAR'] },
          answering: {
            status: 'INSUFFICIENT_EVIDENCE',
            reason_code: 'B3_ANSWER_REJECTED',
            message: 'B3 chưa xác minh được câu trả lời từ nguồn; không hiển thị bản nháp.',
            draft: null,
            claims: [],
            citations: [],
            manifest: { mode: 'B3_EXPERIMENTAL', components: { b3_evidence_gate: true, b3_answer_verification: true } },
            verification: { version: 'b3-experimental-v1', evidence_gate: { status: 'PASSED' }, answer_verification: { status: 'REJECTED' } },
          },
        },
      },
    ],
  };
  return openSavedChat(browser, async page => {
    const log = page.getByRole('log');
    await expect(log.getByText('Doanh thu thuần FPT năm 2024 đạt 62.849 tỷ VND. [1]')).toBeVisible();
    await expect(log.getByText(/B3 chưa xác minh được câu trả lời từ nguồn/)).toBeVisible();
    const panel = page.getByRole('complementary', { name: 'Nguồn của câu trả lời đang xem' });
    await page.getByRole('log').getByRole('button', { name: 'Xem 1 nguồn của câu trả lời' }).click();
    await expect(panel.locator(`a[href="${b3Url}"]`).first()).toBeVisible();
    return 'Chromium: hiển thị đúng câu trả lời B3 đã xác minh (kèm citation PDF) và thông báo chặn an toàn khi B3 từ chối.';
  }, undefined, b3Chat, { info });
}

