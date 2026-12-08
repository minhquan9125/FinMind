import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const repo = fileURLToPath(new URL('../../../../', import.meta.url));
const execute = promisify(execFile);
export const python = process.env.FINMIND_QA_PYTHON || join(repo, '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');

const qaFileCache = new Map();
const selectorCache = new Map();

function offlineEnvironment(directory) {
  const systemKeys = /^(PATH|SYSTEMROOT|WINDIR|COMSPEC|PATHEXT|USERPROFILE|HOME|APPDATA|LOCALAPPDATA|PROCESSOR_ARCHITECTURE|SYSTEMDRIVE)$/i;
  const system = Object.fromEntries(Object.entries(process.env).filter(([key]) => systemKeys.test(key)));
  return {
    ...system,
    TEMP: directory,
    TMP: directory,
    TMPDIR: directory,
    PYTHONUTF8: '1',
    PYTEST_DISABLE_PLUGIN_AUTOLOAD: '1',
    HF_HUB_OFFLINE: '1',
    TRANSFORMERS_OFFLINE: '1',
    JWT_SECRET_KEY: randomBytes(32).toString('hex'),
    ADMIN_STATE_BACKEND: 'sqlite',
    ADMIN_JOBS_DIRECTORY: join(directory, 'jobs'),
    ADMIN_INGESTION_DIRECTORY: join(directory, 'ingestion'),
    RESEARCH_WARMUP_ENABLED: '0',
  };
}

async function executePytestRaw(selectors) {
  if (!existsSync(python)) {
    return { exitCode: 4, nodes: {}, collectionErrors: {}, reason: 'Thiếu Python của FinMind. Thiết lập FINMIND_QA_PYTHON tới Python có dependencies backend.' };
  }
  const directory = await mkdtemp(join(tmpdir(), 'finmind-qa-pytest-'));
  try {
    await writeFile(join(directory, 'selectors.json'), JSON.stringify([...new Set(selectors)]), 'utf8');
    const bridge = fileURLToPath(new URL('./pytest-bridge.py', import.meta.url));
    try {
      const processResult = await execute(python, ['-s', bridge, directory], {
        cwd: join(repo, 'backend'),
        env: offlineEnvironment(directory),
        timeout: 150_000,
        maxBuffer: 5_000_000,
        windowsHide: true,
      });
      const batch = JSON.parse(await readFile(join(directory, 'outcomes.json'), 'utf8'));
      batch.stdout = processResult.stdout;
      batch.stderr = processResult.stderr;
      if (batch.exitCode >= 3) batch.reason = (processResult.stderr || processResult.stdout).trim().slice(-1400);
      return batch;
    } catch (error) {
      const missing = error.stderr?.match(/ModuleNotFoundError: No module named ['"]([^'"]+)['"]/);
      return { exitCode: 4, nodes: {}, collectionErrors: {}, stdout: error.stdout ?? '', stderr: error.stderr ?? '',
        reason: missing ? 'Thiếu Python package ' + missing[1] : 'Pytest không tạo được kết quả của lần chạy: ' + (error.message || '').slice(0, 300) };
    }
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

function matchesSelector(nodeId, selector) {
  return nodeId === selector || nodeId.startsWith(selector + '[') || nodeId.startsWith(selector + '::');
}

export async function runPytest(selectors) {
  const uniqueSelectors = [...new Set(selectors)];
  const qaFiles = [];
  const otherSelectors = [];

  for (const selector of uniqueSelectors) {
    const file = selector.split('::')[0];
    if (file.startsWith('tests/qa_v11/')) {
      if (!qaFiles.includes(file)) qaFiles.push(file);
    } else {
      otherSelectors.push(selector);
    }
  }

  const mergedNodes = {};
  const mergedCollectionErrors = {};
  const rawRuns = [];
  let worstExitCode = 0;
  const reasons = [];

  for (const file of qaFiles) {
    if (!qaFileCache.has(file)) {
      qaFileCache.set(file, await executePytestRaw([file]));
    }
    const batch = qaFileCache.get(file);
    rawRuns.push({ selectors: [file], stdout: batch.stdout ?? '', stderr: batch.stderr ?? '' });
    if ((batch.exitCode ?? 0) > worstExitCode) worstExitCode = batch.exitCode;
    if (batch.reason) reasons.push(batch.reason);
    Object.assign(mergedCollectionErrors, batch.collectionErrors ?? {});
    for (const [nodeId, nodeVal] of Object.entries(batch.nodes ?? {})) {
      if (uniqueSelectors.some(sel => matchesSelector(nodeId, sel))) {
        mergedNodes[nodeId] = nodeVal;
      }
    }
  }

  if (otherSelectors.length) {
    const cacheKey = otherSelectors.slice().sort().join('|');
    if (!selectorCache.has(cacheKey)) {
      selectorCache.set(cacheKey, await executePytestRaw(otherSelectors));
    }
    const batch = selectorCache.get(cacheKey);
    rawRuns.push({ selectors: otherSelectors, stdout: batch.stdout ?? '', stderr: batch.stderr ?? '' });
    if ((batch.exitCode ?? 0) > worstExitCode) worstExitCode = batch.exitCode;
    if (batch.reason) reasons.push(batch.reason);
    Object.assign(mergedCollectionErrors, batch.collectionErrors ?? {});
    for (const [nodeId, nodeVal] of Object.entries(batch.nodes ?? {})) {
      if (uniqueSelectors.some(sel => matchesSelector(nodeId, sel))) {
        mergedNodes[nodeId] = nodeVal;
      }
    }
  }

  return {
    exitCode: worstExitCode,
    nodes: mergedNodes,
    collectionErrors: mergedCollectionErrors,
    rawRuns,
    ...(reasons.length ? { reason: reasons.join(' | ') } : {}),
  };
}

export function resultForSelector(batch, selector) {
  const nodes = Object.entries(batch.nodes ?? {}).filter(([id]) => matchesSelector(id, selector));
  if (!nodes.length) {
    return {
      selector,
      status: 'blocked',
      detail: batch.collectionErrors?.[selector.split('::')[0]] || batch.reason ||
        'Không có kết quả pytest cho selector. Exit code: ' + batch.exitCode,
    };
  }
  const obstruction = nodes.find(([, node]) => node.status === 'failed') ||
    nodes.find(([, node]) => node.status !== 'passed' || !node.tested);
  if (!obstruction) return { selector, status: 'passed', detail: nodes.length + ' biến thể đạt.' };
  return {
    selector,
    status: obstruction[1].status === 'failed' ? 'failed' : 'blocked',
    detail: obstruction[1].detail || 'Test chưa tới bước assertion.',
  };
}
