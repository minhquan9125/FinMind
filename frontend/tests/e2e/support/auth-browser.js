import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

export function chatRefreshOnceNoDuplicate(browser, item, info) {
  let postMessages = 0;
  let refreshCount = 0;
  let accessToken = 'expired-access-1';
  const session = { session_id: 's-refresh-1', execution_mode: 'LIVE', revision: 1, messages: [] };

  return isolatedPage(browser, async page => {
    await seedAuth(page, { token: accessToken, refreshToken: 'valid-refresh-1', extraInit: { chatSession: 's-refresh-1' } });
    await page.goto(origin + '/research');
    const composer = page.getByLabel('Câu hỏi', { exact: true });
    await composer.fill('Doanh thu FPT 2024?');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('log').getByText('Doanh thu FPT 2024?')).toBeVisible();
    await expect(page.getByRole('log').getByText(/FPT 2024 đạt/)).toBeVisible();
    expect(refreshCount).toBe(1);
    expect(postMessages).toBe(1);
    return 'Chromium: access token hết hạn khi gửi tin Chat chỉ refresh 1 lần và ghi đúng 1 tin nhắn trên server.';
  }, async (route, url) => {
    const req = route.request();
    const auth = req.headers().authorization || '';
    if (url.pathname === '/api/v1/auth/refresh') {
      refreshCount += 1;
      accessToken = 'fresh-access-2';
      return route.fulfill({ json: { data: {
        access_token: accessToken, refresh_token: 'valid-refresh-2', expires_in: 900,
        user: { user_id: 'qa-owner', email: 'qa@example.com', full_name: 'QA Owner', roles: ['RESEARCHER'] },
      } } });
    }
    if (url.pathname === '/api/research/chat/sessions') {
      return route.fulfill({ json: { items: [{ session_id: 's-refresh-1', preview: 'Phiên mới', updated_at: '2026-11-20T00:00:00Z' }] } });
    }
    if (url.pathname === '/api/research/chat/sessions/s-refresh-1') {
      return route.fulfill({ json: session });
    }
    if (url.pathname === '/api/research/chat/sessions/s-refresh-1/messages' && req.method() === 'POST') {
      if (auth !== 'Bearer fresh-access-2') {
        return route.fulfill({ status: 401, json: { detail: 'Expired token' } });
      }
      postMessages += 1;
      const body = req.postDataJSON();
      session.revision += 1;
      session.messages.push(
        { role: 'user', content: body.question },
        { role: 'assistant', content: 'FPT 2024 đạt 62.849 tỷ VND.', result: { execution_mode: 'LIVE', scope: { companies: ['FPT'] }, answering: { status: 'DRAFT_READY', citations: [] } } },
      );
      return route.fulfill({ json: session });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function expiredRefreshRedirectsToLogin(browser, item, info) {
  let refreshCount = 0;
  return isolatedPage(browser, async page => {
    await seedAuth(page, { token: 'expired-access', refreshToken: 'expired-refresh', extraInit: { chatSession: 's-exp-1' } });
    await page.goto(origin + '/research');
    await expect(page).toHaveURL(/\/login$/);
    expect(refreshCount).toBeLessThanOrEqual(1);
    return 'Chromium: cả access và refresh token đều hết hạn -> không lặp refresh vô hạn và điều hướng về /login.';
  }, async (route, url) => {
    if (url.pathname === '/api/v1/auth/refresh') {
      refreshCount += 1;
      return route.fulfill({ status: 401, json: { detail: 'Refresh token expired' } });
    }
    if (url.pathname.startsWith('/api/research/')) {
      return route.fulfill({ status: 401, json: { detail: 'Access token expired' } });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function reopenSessionWithExpiredAccess(browser, item, info) {
  let refreshed = false;
  const saved = {
    session_id: 's-reopen-1', execution_mode: 'LIVE', revision: 1,
    messages: [
      { role: 'user', content: 'Câu hỏi cũ của A?' },
      { role: 'assistant', content: 'Trả lời cũ của A.', result: { execution_mode: 'LIVE', scope: { companies: ['FPT'] }, answering: { status: 'DRAFT_READY', citations: [] } } },
    ],
  };
  return isolatedPage(browser, async page => {
    await seedAuth(page, { token: 'old-access', refreshToken: 'valid-refresh', extraInit: { chatSession: 's-reopen-1' } });
    await page.goto(origin + '/research');
    await expect(page.getByRole('log').getByText('Câu hỏi cũ của A?')).toBeVisible();
    const composer = page.getByLabel('Câu hỏi', { exact: true });
    await composer.fill('Câu hỏi mới sau refresh?');
    await page.getByRole('button', { name: 'Gửi', exact: true }).click();
    await expect(page.getByRole('log').getByText('Câu hỏi mới sau refresh?')).toBeVisible();
    expect(refreshed).toBe(true);
    return 'Chromium: mở lại phiên đã lưu khi token hết hạn tự refresh mượt và gửi tiếp được câu mới.';
  }, async (route, url) => {
    const auth = route.request().headers().authorization || '';
    if (url.pathname === '/api/v1/auth/refresh') {
      refreshed = true;
      return route.fulfill({ json: { data: {
        access_token: 'new-access-ok', refresh_token: 'new-refresh-ok', expires_in: 900,
        user: { user_id: 'qa-owner', email: 'qa@example.com', full_name: 'QA Owner', roles: ['RESEARCHER'] },
      } } });
    }
    if (url.pathname.startsWith('/api/research/') && auth !== 'Bearer new-access-ok') {
      return route.fulfill({ status: 401, json: { detail: 'Access expired' } });
    }
    if (url.pathname === '/api/research/chat/sessions') {
      return route.fulfill({ json: { items: [{ session_id: 's-reopen-1', preview: 'Câu hỏi cũ của A?', updated_at: '2026-11-20T00:00:00Z' }] } });
    }
    if (url.pathname === '/api/research/chat/sessions/s-reopen-1') return route.fulfill({ json: saved });
    if (url.pathname === '/api/research/chat/sessions/s-reopen-1/messages') {
      saved.revision += 1;
      saved.messages.push(
        { role: 'user', content: 'Câu hỏi mới sau refresh?' },
        { role: 'assistant', content: 'Phản hồi mới sau refresh.', result: { execution_mode: 'LIVE', scope: { companies: ['FPT'] }, answering: { status: 'DRAFT_READY', citations: [] } } },
      );
      return route.fulfill({ json: saved });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}
