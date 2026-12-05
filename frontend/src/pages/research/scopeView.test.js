import test from 'node:test';
import assert from 'node:assert/strict';
import { cleanContextBanner, scopeChips, outcomeNotice, followUps } from './scopeView.js';

test('scope chips map COMPANY_PROFILE, OWNERS_EQUITY, ratios and clean context banners', () => {
  const chips = scopeChips({
    scope: {
      companies: ['FPT'],
      periods: ['2025-YEAR', '2026-09'],
      metric_code: 'OWNERS_EQUITY',
      source_type: 'COMPANY_PROFILE',
    },
  });
  assert.deepEqual(chips.map(c => c.value), ['FPT', 'Năm 2025, Tháng 09/2026', 'Vốn chủ sở hữu', 'Hồ sơ doanh nghiệp']);
  assert.equal(
    cleanContextBanner('Công ty: FPT | Kỳ: LATEST_AVAILABLE_PERIOD | Chỉ tiêu: OWNERS_EQUITY | Nguồn: COMPANY_PROFILE'),
    'Công ty: FPT | Kỳ: Kỳ mới nhất | Chỉ tiêu: Vốn chủ sở hữu | Nguồn: Hồ sơ doanh nghiệp'
  );
});

test('scope chips show only backend-resolved fields and hide private state', () => {
  const chips = scopeChips({ scope: { companies: ['FPT'], periods: ['2025-Q2'], metric_code: 'NET_REVENUE',
    source_type: 'BCTC', _pending_metric: 'X', _clarification_state: {} } });
  assert.deepEqual(chips.map(c => c.value), ['FPT', 'Quý 2/2025', 'Doanh thu thuần', 'Báo cáo tài chính']);
  assert.deepEqual(scopeChips(null), []);
  assert.deepEqual(scopeChips({ scope: { companies: [], periods: null } }), []);
});

test('latest-period marker and year are readable', () => {
  assert.equal(scopeChips({ scope: { periods: ['LATEST_AVAILABLE_PERIOD'] } })[0].value, 'Kỳ mới nhất');
  assert.equal(scopeChips({ scope: { periods: ['2025'] } })[0].value, 'Năm 2025');
});

test('price scope shows a readable day and metric instead of raw codes', () => {
  const chips = scopeChips({ scope: { companies: ['FPT'], periods: ['2026-11-12'], metric_code: 'LAST_PRICE', source_type: 'PRICE' } });
  assert.deepEqual(chips.map(c => c.value), ['FPT', '12/11/2026', 'Giá gần nhất', 'Giá cổ phiếu']);
});

test('unanswerable outcomes get a plain-language explanation, answers do not', () => {
  assert.match(outcomeNotice({ status: 'NO_DATA', reason_code: 'NO_DATA' }), /chưa có đoạn nguồn/);
  assert.match(outcomeNotice({ status: 'UNSUPPORTED', reason_code: 'SOURCE_NOT_AVAILABLE' }), /báo cáo thường niên/);
  assert.equal(outcomeNotice({ status: 'DRAFT_READY' }), null);
  assert.equal(outcomeNotice(null), null);
});

test('a specific no-data reason keeps the backend message instead of the generic notice', () => {
  assert.equal(outcomeNotice({ status: 'NO_DATA', reason_code: 'PRICE_UNIT_UNVERIFIED', scope: { source_type: 'PRICE' } }), null);
  assert.equal(outcomeNotice({ status: 'NO_DATA', reason_code: 'PRICE_UNAVAILABLE' }), null);
});

test('news with no matching articles gets a news-specific explanation', () => {
  const notice = outcomeNotice({ status: 'NO_DATA', reason_code: 'NO_DATA', scope: { source_type: 'NEWS' } });
  assert.match(notice, /Kho tin tức/);
  assert.doesNotMatch(notice, /chỉ tiêu/);
});

test('follow-ups come from the returned scope and are suppressed while choices are pending', () => {
  const result = { status: 'DRAFT_READY', scope: { companies: ['FPT'], source_type: 'BCTC' },
    evidence_pack: { items: [{}] } };
  assert.deepEqual(followUps(result).map(f => f.id), ['source', 'news', 'price']);
  assert.deepEqual(followUps(result, true), []);
  assert.deepEqual(followUps({ status: 'ASK_CLARIFICATION', scope: { companies: ['FPT'] } }), []);
  assert.deepEqual(followUps({ status: 'NO_DATA', scope: {} }), []);
});

test('no source follow-up for prices, no duplicate source-type follow-up', () => {
  const price = { status: 'EVIDENCE_READY', scope: { companies: ['VCB'], source_type: 'PRICE' },
    evidence_pack: { items: [{}] } };
  assert.deepEqual(followUps(price).map(f => f.id), ['news']);
});


test('backend suggestions render across GREETING/UNSUPPORTED statuses, filter invalid items, and respect hasChoices', () => {
  const greeting = {
    status: 'GREETING',
    reason_code: 'SMALL_TALK_GREETING',
    suggestions: [
      { id: 'p1', label: '  Giá FPT hôm nay  ', reply: '  Giá FPT hôm nay  ' },
      { id: 'p1', label: 'Duplicate id', reply: 'Duplicate' },
      { id: 'bad1', label: '', reply: 'reply' },
      { id: 'bad2', label: 'Too long ' + 'x'.repeat(80), reply: 'reply' },
      { id: 'bad3', label: 'Good label', reply: '' },
      { id: 'p2', label: 'Tin mới VCB', reply: 'Tin tức VCB mới nhất' },
      { id: 'p3', label: 'Bạn làm được gì?', reply: 'Bạn làm được gì?' },
      { id: 'p4', label: 'Should be sliced', reply: '4th' },
    ],
  };
  assert.deepEqual(followUps(greeting), [
    { id: 'p1', label: 'Giá FPT hôm nay', reply: 'Giá FPT hôm nay' },
    { id: 'p2', label: 'Tin mới VCB', reply: 'Tin tức VCB mới nhất' },
    { id: 'p3', label: 'Bạn làm được gì?', reply: 'Bạn làm được gì?' },
  ]);
  assert.deepEqual(followUps({ status: 'UNSUPPORTED', suggestions: [{ id: 'a', label: 'Xem FPT', reply: 'Thông tin công ty FPT' }] }).length, 1);
  assert.deepEqual(followUps(greeting, true), []);
  assert.deepEqual(followUps({ status: 'GREETING', suggestions: [{ id: '', label: 'Bad', reply: 'Bad' }] }), []);
});
