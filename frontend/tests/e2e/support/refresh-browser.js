import { expect } from '@playwright/test';
import { isolatedPage, origin } from './browser-checks.js';

export async function concurrentRefresh(browser, item, info) {
  const calls = [];
  const user = { id: 'qa-refresh-owner', email: 'refresh@example.com', roles: ['RESEARCHER'] };
  return isolatedPage(browser, async page => {
    await page.addInitScript(user => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({
        user, token: 'qa-old-access', refreshToken: 'qa-refresh-token',
        expiresAtTimestamp: Date.now() + 60_000,
      }));
    }, user);
    await page.goto(origin + '/login');
    const statuses = await page.evaluate(async () => {
      const { authorizedFetch } = await import('/src/shared/api/authorization.js');
      const results = await Promise.all([
        authorizedFetch('/api/watchlist'), authorizedFetch('/api/companies'),
      ]);
      return results.map(response => response.status);
    });
    expect(statuses).toEqual([200, 200]);
    expect(calls.filter(call => call.path === '/api/v1/auth/refresh')).toHaveLength(1);
    for (const path of ['/api/watchlist', '/api/companies']) {
      const requests = calls.filter(call => call.path === path);
      expect(requests).toHaveLength(2);
      expect(requests.map(request => request.authorization)).toEqual([
        'Bearer qa-old-access', 'Bearer qa-new-access',
      ]);
    }
    return 'Chromium chạy authorizedFetch thật: hai API 401 đồng thời dùng chung một refresh, mỗi API chỉ thử lại một lần và đều nhận 200.';
  }, async (route, url) => {
    const request = route.request();
    calls.push({ path: url.pathname, authorization: request.headers().authorization });
    if (url.pathname === '/api/v1/auth/refresh') {
      expect(request.method()).toBe('POST');
      expect(request.postDataJSON().refresh_token).toBe('qa-refresh-token');
      return route.fulfill({ json: { data: {
        access_token: 'qa-new-access', refresh_token: 'qa-new-refresh', expires_in: 900,
        user: { user_id: user.id, email: user.email, full_name: 'QA Refresh', roles: user.roles },
      } } });
    }
    if (['/api/watchlist', '/api/companies'].includes(url.pathname)) {
      return route.fulfill(request.headers().authorization === 'Bearer qa-new-access'
        ? { json: { items: [] } }
        : { status: 401, json: { detail: 'QA expired access token' } });
    }
    return route.abort('failed');
  }, { info });
}
