import { expect, test } from '@playwright/test';
import { cases, coverage } from './catalog.js';
import { resultForSelector, runPytest } from './backend.js';
import { browserChecks } from './browser-checks.js';

async function attach(info, status, actual) {
  await info.attach('qa-outcome', {
    contentType: 'application/json',
    body: JSON.stringify({ status, actual }),
  });
}

export function makeSprint(sprint) {
  const testCases = cases.filter(item => item.sprint === sprint);
  const items = testCases.map(item => {
    const plan = coverage[item.id];
    return {
      item,
      plan,
      title: '[' + item.id + '] ' + item.title,
      details: {
        tag: '@sprint-' + String(sprint).padStart(2, '0'),
        annotation: [{ type: 'phạm vi', description: plan.mode }],
      },
    };
  });

  async function run(entry, browser, info) {
    const { item, plan } = entry;
    const checks = plan.selectors ?? [];

    if (!plan.browser && !checks.length) {
      const status = plan.mode === 'blocked' ? 'Blocked' : 'Not Executed';
      await attach(info, status, plan.reason);
      test.skip(true, plan.reason);
      return;
    }

    const actualParts = [];
    let backendPartial = false;
    let backendBlocked = false;

    if (checks.length) {
      const compiled = await test.step('Chạy kiểm thử backend/dữ liệu cho ' + item.id, () => runPytest(checks));
      const results = checks.map(selector => resultForSelector(compiled, selector));
      await info.attach('pytest-results', {
        contentType: 'application/json',
        body: JSON.stringify({ caseId: item.id, selectors: checks, ...compiled }),
      });
      const detail = results.map(result => result.selector + ' [' + result.status + '] ' + result.detail).join('\n');
      if (results.some(result => result.status === 'failed')) {
        await attach(info, 'Fail', detail);
        expect(results.every(result => result.status !== 'failed'), detail).toBe(true);
      }
      if (results.some(result => result.status === 'blocked')) {
        backendBlocked = true;
      }
      actualParts.push(detail);
    }

    if (plan.browser) {
      try {
        const uiActual = await test.step('Chạy kiểm thử giao diện Chromium cho ' + item.id, () =>
          browserChecks[plan.browser](browser, item, info),
        );
        actualParts.push(uiActual);
      } catch (error) {
        await attach(info, 'Fail', error.message);
        throw error;
      }
    }

    if (backendBlocked) {
      const detail = actualParts.join('\n');
      await attach(info, 'Blocked', detail);
      test.skip(true, 'Thiếu kết quả pytest hoặc điều kiện chạy fixture.');
      return;
    }

    if (plan.mode === 'partial') {
      backendPartial = true;
      const reasonText = 'Phạm vi phép kiểm hỗ trợ: ' + plan.reason + '\n' + actualParts.join('\n');
      await attach(info, 'Not Executed', reasonText);
      test.skip(true, plan.reason);
      return;
    }

    if (plan.mode !== 'automatic' && !backendPartial) {
      await attach(info, 'Not Executed', actualParts.join('\n') + '\nPhần còn lại: ' + plan.reason);
      test.skip(true, plan.reason);
      return;
    }

    const summary = plan.reason ? plan.reason + '\n' + actualParts.join('\n') : actualParts.join('\n');
    await attach(info, 'Pass', summary.trim());
  }

  return { items, run };
}
