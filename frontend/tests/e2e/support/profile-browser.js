import { expect } from '@playwright/test';
import { isolatedPage, origin } from './browser-checks.js';

export function profileUsesCurrentSession(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    for (const [id, name, email] of [
      ['qa-a', 'Người dùng QA Alpha', 'qa-a@example.com'],
      ['qa-b', 'Người dùng QA Beta', 'qa-b@example.com'],
    ]) {
      await page.evaluate(({ id, name, email }) => {
        localStorage.setItem('finmind_auth_session', JSON.stringify({
          token: 'qa-profile-' + id, expiresAtTimestamp: Date.now() + 60_000,
          user: { id, name, email, roles: ['RESEARCHER'] },
        }));
      }, { id, name, email });
      await page.goto(origin + '/profile');
      await expect(page.getByRole('heading', { name: 'Hồ sơ cá nhân' })).toBeVisible();
      const details = page.locator('dl');
      await expect(details.getByText(name, { exact: true })).toBeVisible();
      await expect(details.getByText(email, { exact: true })).toBeVisible();
      if (id === 'qa-b') {
        await expect(page.getByText('qa-a@example.com', { exact: true })).toHaveCount(0);
        await expect(page.getByText('Người dùng QA Alpha', { exact: true })).toHaveCount(0);
      }
      await page.getByRole('link', { name: 'Đặt lại mật khẩu', exact: true }).click();
      await expect(page).toHaveURL(origin + '/forgot-password');
      await expect(page.locator('input[type="email"]')).toBeVisible();
    }
    return 'Chromium: trang hồ sơ lấy đúng tên/email từ từng phiên QA A/B, chuyển sang B không giữ A, cả hai liên kết đặt lại mật khẩu mở đúng form.';
  }, undefined, { info });
}
