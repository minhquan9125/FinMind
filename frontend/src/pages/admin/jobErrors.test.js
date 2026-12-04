import test from 'node:test';
import assert from 'node:assert/strict';
import {jobErrorView} from './jobErrors.js';

test('admin can read detailed collector error with phase/provider/status', () => {
  const view = jobErrorView({error:'HTTPStatusError', error_detail:{code:'HTTPStatusError',
    message:'429 Too Many Requests', phase:'LISTING', provider:'fireant', http_status:429,
    occurred_at:'2026-12-03T00:00:00Z'}});
  assert.equal(view.message,'429 Too Many Requests');
  assert.equal(view.phase,'Lấy danh sách bài');
  assert.equal(view.httpStatus,429);
  assert.equal(view.provider,'fireant');
});

test('old generic ValueError is explicitly unknown, not attributed to FireAnt blocking', () => {
  const view=jobErrorView({error:'ValueError',phase:'COLLECTING'});
  assert.match(view.message,/chưa có thông báo chi tiết/);
  assert.equal(view.code,'ValueError');
  assert.equal(view.occurredAt,null);
  assert.equal(jobErrorView({}),null);
});

test('known job errors and follow-up pipeline errors are readable', () => {
  assert.match(jobErrorView({error:'JOB_NOT_RUNNING',phase:'SAVING_ARTICLES'}).message,/không còn/);
  assert.equal(jobErrorView({pipeline:{error_detail:{code:'ValueError',message:'Failed publish',phase:'PUBLISHING'}}}).phase,'Nạp và chuyển corpus');
});
