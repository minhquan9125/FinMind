import test from 'node:test';
import assert from 'node:assert/strict';
import { answerMode, corpusLabel, routeLabel, routingView, groundingView, b3View, stepTimes } from './traceMetrics.js';

const details = {
  router: { route: 'BOTH', adapters: ['GRAPH', 'CONTENT', 'NEW'], graph_calls: 1, vector_calls: 2 },
  evidence_types: { NEWS: 1, BCTN: 3 },
  grounding: { status: 'DRAFT_READY', reason_code: 'OK', citations: 2, response_mode: 'NATURAL',
    checks: { citation_binding: true, support_quote_check: true, numeric_source_check: false },
    draft_rejected_reason: 'UNSUPPORTED_NUMBER' },
  b3: { b3_evidence_gate: false, b3_answer_verification: false },
};

test('routing view names the route, adapters and sorts evidence types by count', () => {
  const view = routingView(details);
  assert.equal(view.route, 'Đồ thị rồi tìm nội dung');
  assert.deepEqual(view.adapters, ['Graph', 'Nội dung (vector)', 'NEW']);
  assert.equal(view.graphCalls, 1); assert.equal(view.vectorCalls, 2);
  assert.deepEqual(view.evidenceTypes.map(t => t.type), ['BCTN', 'NEWS']);
  assert.equal(routeLabel('SOMETHING'), 'SOMETHING');
  assert.equal(routeLabel(null), 'Không xác định');
});

test('older requests without the new details give null, not made-up values', () => {
  assert.equal(routingView({}), null);
  assert.equal(routingView(undefined), null);
  assert.equal(groundingView({}), null);
  assert.deepEqual(b3View({}), []);
  assert.deepEqual(b3View(undefined), []);
});

test('grounding view lists only checks the backend reported and the rejected draft reason', () => {
  const view = groundingView(details);
  assert.equal(view.status, 'DRAFT_READY'); assert.equal(view.citations, 2);
  assert.deepEqual(view.checks.map(c => [c.key, c.enabled]),
    [['citation_binding', true], ['support_quote_check', true], ['numeric_source_check', false]]);
  assert.equal(view.rejectedReason, 'UNSUPPORTED_NUMBER');
  assert.equal(groundingView({ grounding: { status: 'X' } }).rejectedReason, null);
});

test('B3 components are reported as disabled when the manifest says so', () => {
  const view = b3View(details);
  assert.deepEqual(view.map(v => [v.label, v.enabled]), [['Evidence Gate (B3)', false], ['Answer Verification (B3)', false]]);
});

test('overview service cards show measured pipeline numbers and say when nothing was recorded', async () => {
  const { pipelineServices } = await import('./traceMetrics.js');
  const empty = pipelineServices(null);
  assert.deepEqual(empty.map(s => s.id), ['graph', 'gate', 'verifier']);
  assert.equal(empty[0].label, 'Chưa có lượt hỏi');
  assert.equal(empty[1].tone, 'neutral');
  const day = pipelineServices({ requests_observed: 5, graph_calls: 3, vector_calls: 4, routes: { BOTH: 2, VECTOR: 3 },
    grounded_answers: 4, drafts_rejected_by_source_check: 1, b3: { b3_evidence_gate: false, b3_answer_verification: false } });
  assert.equal(day[0].label, '3 lần hôm nay'); assert.equal(day[0].tone, 'success');
  assert.match(day[0].desc, /BOTH 2, VECTOR 3/);
  assert.equal(day[1].label, 'Đang tắt'); assert.match(day[1].desc, /4 câu trả lời có nguồn, 1 bản nháp Gemini bị bác/);
  assert.match(day[2].desc, /tắt trong cấu hình/);
  assert.equal(pipelineServices({ requests_observed: 1, graph_calls: 0, vector_calls: 1, routes: {}, b3: { b3_evidence_gate: true } })[1].label, 'Đang bật');
  assert.equal(pipelineServices({ requests_observed: 2, graph_calls: 0, vector_calls: 0, routes: {} })[0].tone, 'neutral');
});

test('a request outside the router still names its path, loaders and measured calls', () => {
  const view = routingView({ router: null, path: 'MARKET_LOOKUP', evidence_types: { NEWS: 8, PRICE_TREND: 1 }, retrieval_calls: { graph: 0, vector: 2 } });
  assert.equal(view.route, 'Giá, xu hướng và phân tích đã lưu');
  assert.deepEqual(view.adapters, ['Tin tức', 'Xu hướng giá']);
  assert.deepEqual([view.graphCalls, view.vectorCalls], [0, 2]);
  const old = routingView({ router: null, evidence_types: { NEWS: 1 } });
  assert.equal(old.route, 'Không qua bộ định tuyến Graph/Vector');
  assert.equal(old.graphCalls, null);
});

test('step times separate measured, not needed and never measured', () => {
  const measured = { calls: [{}], details: { retrieval_calls: {}, timings: { retrieval_seconds: 1.5, answer_seconds: 2 } } };
  assert.deepEqual(stepTimes(measured), { retrieval: '1,5 giây', answer: '2 giây' });
  assert.deepEqual(stepTimes({ calls: [], details: { retrieval_calls: {} } }),
    { retrieval: 'Không cần tìm bằng chứng', answer: 'Không gọi AI (hệ thống tự dựng câu trả lời)' });
  assert.deepEqual(stepTimes({ calls: [{}], details: {} }), { retrieval: 'Lượt cũ chưa đo', answer: 'Lượt cũ chưa đo' });
});

test('the answer mode is a method, never the status code', () => {
  assert.equal(answerMode({ outcome: 'SUCCESS', response_mode: 'SUCCESS' }), 'AI viết từ nguồn');
  assert.equal(answerMode({ outcome: 'SUCCESS', response_mode: 'NEW_MODE' }), 'NEW_MODE');
  assert.equal(answerMode({ outcome: 'ERROR', response_mode: 'GEMINI_UNAVAILABLE' }), 'Không có câu trả lời (GEMINI_UNAVAILABLE)');
  assert.equal(answerMode({ outcome: 'CLARIFICATION', response_mode: null }), 'Không sinh câu trả lời');
});

test('the corpus version is shown, not saved, or not used', () => {
  assert.equal(corpusLabel({ corpus_version_id: 'c1' }), 'c1');
  assert.equal(corpusLabel({ evidence_types: { NEWS: 2, PRICE_TREND: 1 } }), 'Lượt cũ chưa lưu');
  assert.equal(corpusLabel({ evidence_types: { PRICE: 1 } }), 'Không dùng kho tài liệu');
  assert.equal(corpusLabel({}), 'Không dùng kho tài liệu');
});
