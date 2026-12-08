import { spawn } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { renderReportHtml } from './report-html.js';

const outputRoot = fileURLToPath(new URL('../../../../outputs/qa/', import.meta.url));
const latestPath = join(outputRoot, 'latest.json');

if (!existsSync(latestPath)) {
  console.error('Chưa có kết quả chạy test nào trong outputs/qa/latest.json. Hãy chạy npm.cmd run qa:test hoặc npm.cmd run qa:ui trước.');
  process.exit(1);
}

const latest = JSON.parse(readFileSync(latestPath, 'utf8'));
const runDir = join(outputRoot, latest.runId);
const resultsPath = join(runDir, 'results.json');
if (!existsSync(resultsPath)) {
  console.error('Không tìm thấy file kết quả:', resultsPath);
  process.exit(1);
}

const data = JSON.parse(readFileSync(resultsPath, 'utf8'));
const htmlPath = join(runDir, 'index.html');
writeFileSync(htmlPath, renderReportHtml({ summary: data.summary, rows: data.results }), 'utf8');

console.log('Da xuat bao cao bieu do HTML: ' + htmlPath);
console.log('File CSV mo Excel: ' + join(runDir, 'results.csv'));

if (process.argv.includes('--open')) {
  if (process.platform === 'win32') {
    const child = spawn('cmd.exe', ['/c', 'start', '""', htmlPath], { detached: true, stdio: 'ignore', windowsHide: true });
    child.unref();
  } else {
    const cmd = process.platform === 'darwin' ? 'open' : 'xdg-open';
    const child = spawn(cmd, [htmlPath], { detached: true, stdio: 'ignore' });
    child.unref();
  }
}
