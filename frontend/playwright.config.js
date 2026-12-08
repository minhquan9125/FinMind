import { defineConfig } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const outputRoot = fileURLToPath(new URL('../outputs/qa/', import.meta.url));

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/*.spec.js',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180_000,
  expect: { timeout: 7_000 },
  outputDir: join(outputRoot, 'playwright-test-results'),
  reporter: [
    ['list'],
    ['html', { outputFolder: join(outputRoot, 'playwright-report'), open: 'never' }],
    ['monocart-reporter', {
      name: 'FinMind QA — 6 Sprint Report (670 Test Cases)',
      outputFile: join(outputRoot, 'monocart-report', 'index.html'),
    }],
    ['./tests/e2e/support/sprint-reporter.js', { outputRoot }],
  ],
  webServer: {
    command: 'node ./node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5193 --strictPort',
    url: 'http://127.0.0.1:5193/login',
    reuseExistingServer: false,
    timeout: 45_000,
  },
  use: {
    browserName: 'chromium',
    actionTimeout: 10_000,
    locale: 'vi-VN',
    timezoneId: 'Asia/Ho_Chi_Minh',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});
