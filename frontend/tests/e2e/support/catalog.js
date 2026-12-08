import { readFileSync } from 'node:fs';

export const review = Object.freeze({
  "version": "v11.6",
  "sourceBranch": "cleanup/model-b-20261127",
  "sourceCommit": "504be2877f263286049a661a6a290f2cf4984605",
  "reviewInputs": [
    {
      "name": "C1SE.35_FinMind_Review_TestPlan_TestCase_v11_6_20261204.md",
      "sha256": "39024c747d89625cdab42b4cae07c9db5bca5430b0a1493fe7ec425c33e0b8b5"
    },
    {
      "name": "Gui_Huyen_Review_v11_04-12-2026 (1).md",
      "sha256": "16ad985386534c8af38e9ab5ebe1d7f643732fc275cfde47d33ba3c5deac6d08"
    }
  ]
});

export const cases = JSON.parse(readFileSync(new URL('./cases-v11.json', import.meta.url), 'utf8'));
export const coverage = JSON.parse(readFileSync(new URL('./coverage-v11.json', import.meta.url), 'utf8'));
const expectedCounts = [60, 110, 90, 80, 115, 215];

if (new Set(cases.map(item => item.id)).size !== cases.length ||
    expectedCounts.some((count, index) => cases.filter(item => item.sprint === index + 1).length !== count) ||
    cases.some(item => !coverage[item.id]) || Object.keys(coverage).length !== cases.length) {
  throw new Error('Review v11 phải có đủ 670 mã duy nhất và một ánh xạ cho từng mã.');
}
