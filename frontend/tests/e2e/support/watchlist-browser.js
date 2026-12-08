import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

const allCompanies = [
  { ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
  { ticker: 'VCB', name: 'Ngân hàng TMCP Ngoại thương Việt Nam', sector: 'Ngân hàng', exchange: 'HOSE', latestPeriod: '2024-YEAR' },
];

export function watchlistAddReloadRemove(browser, item, info) {
  const followed = new Set();
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await expect(page.getByText('Danh sách của bạn đang trống')).toBeVisible();
    await page.getByRole('button', { name: 'Thêm doanh nghiệp' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Thêm doanh nghiệp theo dõi' });
    await expect(dialog).toBeVisible();
    await dialog.locator('select').selectOption('FPT');
    await dialog.getByRole('button', { name: 'Thêm vào danh sách' }).click();
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toBeVisible();
    await page.reload();
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toHaveCount(1);
    await page.getByRole('button', { name: 'Bỏ theo dõi FPT' }).click();
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toHaveCount(0);
    await page.reload();
    await expect(page.getByText('Danh sách của bạn đang trống')).toBeVisible();
    return 'Chromium: thêm FPT, reload giữ đúng 1 dòng, bỏ FPT và reload vẫn trống.';
  }, async (route, url) => {
    const p = url.pathname;
    if (p === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (p === '/api/watchlist') {
      const items = [...followed].map(t => allCompanies.find(c => c.ticker === t));
      return route.fulfill({ json: { items, companies: allCompanies } });
    }
    if (p.startsWith('/api/watchlist/')) {
      const sym = p.split('/').at(-1).toUpperCase();
      if (route.request().method() === 'PUT') followed.add(sym);
      if (route.request().method() === 'DELETE') followed.delete(sym);
      return route.fulfill({ status: 200, json: { ok: true } });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistUserIsolationAndLinks(browser, item, info) {
  const storeByUser = {
    'qa-user-a': ['FPT'],
    'qa-user-b': ['VCB'],
  };
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await page.evaluate(() => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({
        token: 'token-qa-user-a', expiresAtTimestamp: Date.now() + 300_000,
        user: { id: 'qa-user-a', name: 'User A', email: 'a@example.com', roles: ['RESEARCHER'] },
      }));
    });
    await page.goto(origin + '/watchlist');
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toHaveCount(0);

    // Switch to User B
    await page.evaluate(() => {
      localStorage.setItem('finmind_auth_session', JSON.stringify({
        token: 'token-qa-user-b', expiresAtTimestamp: Date.now() + 300_000,
        user: { id: 'qa-user-b', name: 'User B', email: 'b@example.com', roles: ['RESEARCHER'] },
      }));
    });
    await page.goto(origin + '/watchlist');
    await expect(page.getByRole('link', { name: 'VCB', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'FPT', exact: true })).toHaveCount(0);
    await page.getByRole('link', { name: 'VCB', exact: true }).click();
    await expect(page).toHaveURL(origin + '/companies/VCB');
    return 'Chromium: User A chỉ thấy FPT, đổi sang User B chỉ thấy VCB và link mở đúng /companies/VCB.';
  }, async (route, url) => {
    const auth = route.request().headers().authorization || '';
    const uid = auth.includes('qa-user-b') ? 'qa-user-b' : 'qa-user-a';
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') {
      const items = (storeByUser[uid] || []).map(t => allCompanies.find(c => c.ticker === t));
      return route.fulfill({ json: { items, companies: allCompanies } });
    }
    if (url.pathname === '/api/companies/VCB') {
      return route.fulfill({ json: { ...allCompanies[1], periods: [], reports: [], sources: [] } });
    }
    return route.fulfill({ json: { items: [] } });
  }, { info });
}

export function watchlistNetworkErrorOnAdd(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page);
    await page.goto(origin + '/watchlist');
    await expect(page.getByText('Danh sách của bạn đang trống')).toBeVisible();
    await page.getByRole('button', { name: 'Thêm doanh nghiệp' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Thêm doanh nghiệp theo dõi' });
    await dialog.locator('select').selectOption('FPT');
    await dialog.getByRole('button', { name: 'Thêm vào danh sách' }).click();
    await expect(page.getByRole('alert').first()).toBeVisible();
    await page.reload();
    await expect(page.getByText('Danh sách của bạn đang trống')).toBeVisible();
    return 'Chromium: lỗi mạng khi thêm FPT hiển thị thông báo lỗi, reload vẫn phản ánh danh sách trống từ server.';
  }, async (route, url) => {
    if (url.pathname === '/api/companies') return route.fulfill({ json: { items: allCompanies } });
    if (url.pathname === '/api/watchlist') return route.fulfill({ json: { items: [], companies: allCompanies } });
    if (url.pathname === '/api/watchlist/FPT' && route.request().method() === 'PUT') return route.abort('timedout');
    return route.fulfill({ json: { items: [] } });
  }, { info });
}
