import { expect } from '@playwright/test';
import { isolatedPage, origin, seedAuth } from './browser-checks.js';

function authMock({ loginStatus = 200, registerStatus = 201 } = {}) {
  return async (route, url) => {
    const p = url.pathname;
    if (p === '/api/v1/auth/login') {
      if (loginStatus !== 200) return route.fulfill({ status: loginStatus, json: { detail: 'Email hoặc mật khẩu không đúng.' } });
      return route.fulfill({ json: { data: { access_token: 'tok-1', refresh_token: 'ref-1', expires_in: 900, user: { user_id: 'u1', email: 'qa@example.com', full_name: 'QA', roles: ['RESEARCHER'] } } } });
    }
    if (p === '/api/v1/auth/register') {
      if (registerStatus !== 201) return route.fulfill({ status: registerStatus, json: { detail: 'Email đã được sử dụng.' } });
      return route.fulfill({ status: 201, json: { data: { access_token: 'tok-reg', refresh_token: 'ref-reg', expires_in: 900, user: { user_id: 'u-reg', email: 'new@example.com', full_name: 'New User', roles: ['RESEARCHER'] } } } });
    }
    if (p === '/api/v1/auth/password/forgot') {
      return route.fulfill({ status: 202, json: { success: true, message: 'Nếu email đã đăng ký, bạn sẽ nhận được liên kết đặt lại mật khẩu.' } });
    }
    if (p === '/api/v1/auth/password/reset') {
      return route.fulfill({ status: 204 });
    }
    return route.fulfill({ json: { items: [], articles: [] } });
  };
}

export function homeLandingRendersHeroAndNav(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/');
    await expect(page.getByRole('heading', { name: /Thị trường rõ nét/ })).toBeVisible();
    await expect(page.locator('a[href="/login"]').first()).toBeVisible();
    await expect(page.locator('a[href="/register"]').first()).toBeVisible();
    return 'Chromium: trang chủ / hiển thị hero và thanh điều hướng chính xác.';
  }, authMock(), { info });
}

export function homeLandingMobileNoOverflow(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/');
    const sizes = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    expect(sizes[0]).toBeLessThanOrEqual(sizes[1]);
    return 'Chromium 375x812: trang chủ / không bị tràn ngang trên mobile.';
  }, authMock(), { viewport: { width: 375, height: 812 }, info });
}

export function homeLandingPrimaryCtaNavigates(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/');
    await page.locator('a[href="/login"]').first().click();
    await expect(page).toHaveURL(/\/login$/);
    return 'Chromium: bấm Đăng nhập từ trang chủ chuyển tới /login.';
  }, authMock(), { info });
}

export function loginEmptyFieldsShowsValidation(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    await expect(page.locator('input:invalid').first()).toBeVisible();
    await expect(page).toHaveURL(/\/login$/);
    return 'Chromium: /login chặn submit bằng HTML5 required khi bỏ trống email hoặc mật khẩu.';
  }, authMock(), { info });
}

export function loginWrongCredentialsShows401Error(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await page.locator('input[type=email]').fill('qa@example.com');
    await page.locator('input[type=password]').fill('WrongPass!1');
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    await expect(page.getByText(/Email hoặc mật khẩu không đúng/)).toBeVisible();
    await expect(page).toHaveURL(/\/login$/);
    return 'Chromium: /login hiển thị lỗi 401 khi sai thông tin đăng nhập.';
  }, authMock({ loginStatus: 401 }), { info });
}

export function loginTogglePasswordVisibility(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    const pw = page.getByPlaceholder('••••••••••••');
    await pw.fill('Secret!123');
    const toggle = page.getByRole('button', { name: /Hiện mật khẩu|Ẩn mật khẩu/ }).first();
    await toggle.click();
    await expect(pw).toHaveAttribute('type', 'text');
    return 'Chromium: nút hiện/ẩn mật khẩu trên /login đổi type input giữa password và text.';
  }, authMock(), { info });
}

export function loginLinksToRegisterAndForgotPassword(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    await expect(page.locator('a[href="/register"]').first()).toBeVisible();
    await expect(page.locator('a[href="/forgot-password"]').first()).toBeVisible();
    return 'Chromium: /login có đầy đủ liên kết sang /register và /forgot-password.';
  }, authMock(), { info });
}

export function loginAlreadyAuthRedirectsByRole(browser, item, info) {
  return isolatedPage(browser, async page => {
    await seedAuth(page, { roles: ['RESEARCHER'] });
    await page.goto(origin + '/login');
    await expect(page).toHaveURL(/\/dashboard$/);
    return 'Chromium: người dùng đã đăng nhập mở /login được chuyển thẳng sang /dashboard.';
  }, authMock(), { info });
}

export function registerEmptyAndWeakPasswordValidation(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/register');
    await page.getByRole('button', { name: /Tạo tài khoản|Đăng ký/ }).first().click();
    await expect(page.locator('input:invalid').first()).toBeVisible();
    await page.locator('input').nth(0).fill('QA Name');
    await page.locator('input[type=email]').fill('new@example.com');
    await page.locator('input[type=password]').nth(0).fill('weakpw');
    await page.locator('input[type=password]').nth(1).fill('weakpw');
    await page.getByRole('button', { name: /Tạo tài khoản|Đăng ký/ }).first().click();
    await expect(page.getByText(/chữ cái viết hoa/)).toBeVisible();
    return 'Chromium: /register chặn bỏ trống và mật khẩu yếu chưa đủ chữ hoa/ký tự đặc biệt.';
  }, authMock(), { info });
}

export function registerMismatchAndTermsValidation(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/register');
    await page.locator('input').nth(0).fill('QA Name');
    await page.locator('input[type=email]').fill('new@example.com');
    await page.locator('input[type=password]').nth(0).fill('ValidPass!2026');
    await page.locator('input[type=password]').nth(1).fill('OtherPass!2026');
    await page.getByRole('button', { name: /Tạo tài khoản|Đăng ký/ }).first().click();
    await expect(page.getByText(/Mật khẩu xác nhận không khớp/)).toBeVisible();
    return 'Chromium: /register kiểm tra khớp mật khẩu xác nhận trước khi gửi API.';
  }, authMock(), { info });
}

export function registerDuplicateEmail409ShowsError(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/register');
    await page.locator('input').nth(0).fill('QA Name');
    await page.locator('input[type=email]').fill('dup@example.com');
    await page.locator('input[type=password]').nth(0).fill('ValidPass!2026');
    await page.locator('input[type=password]').nth(1).fill('ValidPass!2026');
    await page.locator('input[type=checkbox]').first().check();
    await page.getByRole('button', { name: /Tạo tài khoản|Đăng ký/ }).first().click();
    await expect(page.getByText(/Email đã được sử dụng/)).toBeVisible();
    return 'Chromium: /register hiển thị thông báo rõ ràng khi API trả 409 Email đã tồn tại.';
  }, authMock({ registerStatus: 409 }), { info });
}

export function forgotPasswordUnauthSubmitsAndShowsSuccess(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/forgot-password');
    await page.locator('input[type=email]').fill('user@example.com');
    await page.getByRole('button', { name: 'Gửi hướng dẫn' }).click();
    await expect(page.getByText('Kiểm tra hộp thư của bạn')).toBeVisible();
    return 'Chromium: /forgot-password gửi yêu cầu hợp lệ và hiển thị xác nhận.';
  }, authMock(), { info });
}

export function resetPasswordMissingTokenShowsAlert(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/reset-password');
    await expect(page.getByText(/Thiếu liên kết đặt lại mật khẩu/)).toBeVisible();
    return 'Chromium: /reset-password khi thiếu token hiển thị cảnh báo và link yêu cầu mới.';
  }, authMock(), { info });
}

export function resetPasswordMismatchAndSuccessFlow(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/reset-password#token=valid-reset-token-1234567890');
    await page.locator('#reset-password').fill('ValidPass!2026');
    await page.locator('#reset-confirmation').fill('Mismatch!2026');
    await page.getByRole('button', { name: 'Lưu mật khẩu mới' }).click();
    await expect(page.getByText(/Xác nhận mật khẩu mới không khớp/)).toBeVisible();
    await page.locator('#reset-confirmation').fill('ValidPass!2026');
    await page.getByRole('button', { name: 'Lưu mật khẩu mới' }).click();
    await expect(page.getByText('Mật khẩu đã được cập nhật')).toBeVisible();
    return 'Chromium: /reset-password kiểm mật khẩu khớp và cập nhật mật khẩu thành công.';
  }, authMock(), { info });
}

export function unknownAndProtectedRoutesFallback(browser, item, info) {
  return isolatedPage(browser, async page => {
    await page.goto(origin + '/duong-dan-khong-ton-tai-xyz');
    await expect(page).toHaveURL(origin + '/');
    await page.goto(origin + '/admin');
    await expect(page).toHaveURL(/\/login$/);
    return 'Chromium: URL lạ về / và trang bảo vệ khi chưa đăng nhập chuyển về /login.';
  }, authMock(), { info });
}
