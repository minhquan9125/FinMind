import { execFileSync } from 'node:child_process';
import { copyFileSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { cases, coverage, review } from './catalog.js';
import { renderReportHtml } from './report-html.js';

const repository = fileURLToPath(new URL('../../../../', import.meta.url));
const statuses = ['Pass', 'Fail', 'Blocked', 'Not Executed', 'Deferred'];
const idPattern = /\[(TC_S[1-6]_\d{3})\]/;
const csv = value => {
  const text = String(value ?? '');
  return '"' + (/^[=+\-@\t\r]/.test(text) ? "'" : '') + text.replaceAll('"', '""') + '"';
};

function git(...args) {
  try {
    return execFileSync('git', args, { cwd: repository, encoding: 'utf8', windowsHide: true }).trim();
  } catch {
    return null;
  }
}

export default class SprintReporter {
  constructor({ outputRoot }) {
    this.outputRoot = outputRoot;
  }

  onBegin(config, suite) {
    this.entries = new Map();
    this.selected = new Set(suite.allTests().map(test => test.title.match(idPattern)?.[1]).filter(Boolean));
    const stamp = new Date().toISOString().replace(/[^0-9A-Z]/g, '-');
    this.runId = stamp + '-' + randomUUID().slice(0, 8);
    this.directory = join(this.outputRoot, this.runId);
    const qaFiles = ['backend/tests/qa_v11', 'frontend/tests/e2e', 'docs/qa', 'scripts/qa']
      .flatMap(directory => readdirSync(join(repository, directory), { recursive: true })
        .filter(name => /\.(py|js|json|jsonl|md|csv)$/.test(name))
        .map(name => directory + '/' + name.replaceAll('\\', '/')));
    qaFiles.push('frontend/playwright.config.js', 'frontend/package.json', 'frontend/package-lock.json');
    const filesSha256 = Object.fromEntries(qaFiles.sort().map(name => [
      name, createHash('sha256').update(readFileSync(join(repository, name))).digest('hex'),
    ]));
    this.metadata = {
      ...review,
      runId: this.runId,
      startedAt: new Date().toISOString(),
      commit: git('rev-parse', 'HEAD'),
      branch: git('branch', '--show-current'),
      workingTree: git('status', '--porcelain'),
      node: process.version,
      playwright: config.version,
      platform: process.platform,
      selectedCases: this.selected.size,
      sourceCommitIncluded: git('merge-base', '--is-ancestor', review.sourceCommit, 'HEAD') !== null,
      filesSha256,
      suiteSha256: createHash('sha256').update(JSON.stringify(filesSha256)).digest('hex'),
    };
  }

  onTestEnd(test, result) {
    const id = test.title.match(idPattern)?.[1];
    if (!id) return;
    const attachment = result.attachments.find(item => item.name === 'qa-outcome');
    let observation = {};
    if (attachment) {
      try {
        observation = JSON.parse(attachment.body?.toString('utf8') ?? readFileSync(attachment.path, 'utf8'));
      } catch {
        observation = {};
      }
    }
    let status = 'Not Executed';
    let actual = observation.actual || 'Case được chọn nhưng chưa có kết quả assertion.';
    if (result.status === 'passed' && observation.status === 'Pass') status = 'Pass';
    if (result.status === 'skipped' && statuses.includes(observation.status)) status = observation.status;
    if (['failed', 'timedOut'].includes(result.status)) {
      status = 'Fail';
      actual = observation.status === 'Fail' ? actual : (result.error?.message ?? result.status);
    }
    if (result.status === 'interrupted') actual = 'Lượt chạy bị ngắt trước khi case hoàn tất.';
    const evidence = [];
    for (const item of result.attachments) {
      if (!['trace', 'screenshot', 'pytest-results'].includes(item.name)) continue;
      const extension = { trace: '.zip', screenshot: '.png', 'pytest-results': '.json' }[item.name];
      const relative = 'evidence/' + id + '-' + item.name + '-' + evidence.length + extension;
      try {
        mkdirSync(join(this.directory, 'evidence'), { recursive: true });
        if (item.path) copyFileSync(item.path, join(this.directory, relative));
        else if (item.body) writeFileSync(join(this.directory, relative), item.body);
        else continue;
        evidence.push(relative);
      } catch {
        actual += ' Không sao chép được một tệp đính kèm.';
      }
    }
    this.entries.set(id, { status, actual, evidence, durationMs: result.duration });
  }

  onEnd(result) {
    if (!this.directory || this.entries.size === 0) return;
    mkdirSync(this.directory, { recursive: true });
    const rows = cases.map(item => ({
      id: item.id, sprint: item.sprint, title: item.title, expected: item.expected,
      mode: coverage[item.id].mode, ...this.entries.get(item.id) ?? {
        status: 'Not Executed', actual: this.selected.has(item.id)
          ? 'Đã chọn nhưng lượt chạy chưa tới case.' : 'Case không được chọn trong lượt này.',
        evidence: [], durationMs: null,
      },
    }));
    const totals = Object.fromEntries(statuses.map(status => [status, rows.filter(row => row.status === status).length]));
    const automation = Object.fromEntries(['automatic', 'partial', 'pending', 'manual', 'blocked']
      .map(mode => [mode, rows.filter(row => row.mode === mode).length]));
    const summary = { ...this.metadata, endedAt: new Date().toISOString(), runnerStatus: result.status,
      totals, automation, fullAutomationReady: automation.pending === 0 && automation.partial === 0 };
    writeFileSync(join(this.directory, 'results.json'), JSON.stringify({ summary, results: rows }, null, 2));
    writeFileSync(join(this.directory, 'manifest.json'), JSON.stringify(summary, null, 2));
    const header = ['Test Case ID', 'Sprint', 'Description', 'Coverage', 'Status', 'Actual Results', 'Expected Results', 'Duration (ms)', 'Evidence'];
    const cellRows = rows.map(row => [row.id, row.sprint, row.title, row.mode, row.status, row.actual,
      row.expected, row.durationMs, row.evidence.join(' | ')]);
    writeFileSync(join(this.directory, 'results.csv'), '\uFEFF' + [header, ...cellRows].map(row => row.map(csv).join(',')).join('\r\n'));

    const html = renderReportHtml({ summary, rows });
    writeFileSync(join(this.directory, 'index.html'), html);
    writeFileSync(join(this.outputRoot, 'latest.json'), JSON.stringify(summary, null, 2));
    console.log('Báo cáo sáu sprint: ' + join(this.directory, 'index.html'));
  }
}
