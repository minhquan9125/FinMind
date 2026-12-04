import test from 'node:test';
import assert from 'node:assert/strict';
import { loginDestination } from './loginDestination.js';

test('server admin grant returns to administration despite stale dashboard destination', () => {
  const admin = { email: 'member@example.test', roles: ['RESEARCHER', 'ADMINISTRATOR'] };
  assert.equal(loginDestination(admin, { pathname: '/dashboard' }), '/admin');
  assert.equal(loginDestination(admin), '/admin');
  assert.equal(loginDestination(admin, { pathname: '/admin/ingestion' }), '/admin/ingestion');
});

test('email and stale UI role cannot select admin destination for a researcher', () => {
  const user = { email: 'admin@example.test', role: 'admin', roles: ['RESEARCHER'] };
  assert.equal(loginDestination(user, { pathname: '/admin/ingestion' }), '/dashboard');
  assert.equal(loginDestination(user, { pathname: '/research', search: '?company=FPT' }), '/research?company=FPT');
  for (const pathname of ['//external.test', '/\\external.test', '/login']) assert.equal(loginDestination(user, { pathname }), '/dashboard');
});

test('evaluator and data engineer sub-admin routes are respected on login', () => {
  const evaluatorOnly = { email: 'eval@example.test', roles: ['EVALUATOR'] };
  assert.equal(loginDestination(evaluatorOnly), '/admin/evaluation');
  assert.equal(loginDestination(evaluatorOnly, { pathname: '/admin/users' }), '/admin/evaluation');

  const dualEval = { email: 'dual@example.test', roles: ['RESEARCHER', 'EVALUATOR'] };
  assert.equal(loginDestination(dualEval, { pathname: '/admin/evaluation' }), '/admin/evaluation');
  assert.equal(loginDestination(dualEval, { pathname: '/admin/sources' }), '/dashboard');

  const deOnly = { email: 'de@example.test', roles: ['DATA_ENGINEER'] };
  assert.equal(loginDestination(deOnly), '/admin/ingestion');
  assert.equal(loginDestination(deOnly, { pathname: '/admin/corpus' }), '/admin/corpus');
  assert.equal(loginDestination(deOnly, { pathname: '/admin/sources' }), '/admin/ingestion');
});
