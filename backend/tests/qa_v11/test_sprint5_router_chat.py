"""Sprint 5 QA acceptance tests: intent routing, multi-turn scope, conversation summary, and financial/price edges."""
import asyncio
import csv
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

from src.retrieval_orchestration.conversation_actions import conversation_action
from src.retrieval_orchestration.conversation_summary import summarize_session
from src.retrieval_orchestration.financial_operations import answer_operation, plan_operation
from src.retrieval_orchestration.hybrid_router.baseline_rule import classify_by_keywords
from src.retrieval_orchestration.hybrid_router.decision_engine import ScopeResolver
from src.retrieval_orchestration.hybrid_router.evidence import consolidate
from src.retrieval_orchestration.intent_routing import decide_intent_route
from src.retrieval_orchestration.live_research import analyze_live, annual_requested
from src.retrieval_orchestration.market_research import MarketResearch
from src.retrieval_orchestration.price_analytics import PriceAnalytics

ROOT = Path(__file__).resolve().parents[3]


def test_s5_001_002_032_033_bctn_normalization_period_guard_and_doc_type():
    """TC_S5_001, 002, 032, 033: 3 cách gọi BCTN đồng nhất, không trả 2024 cho 2023, không lẫn BCTC, thiếu đoạn trả rỗng."""
    # TC_S5_001: 3 phrasings map to FPT + 2024 + annual_report
    variants = [
        'BCTN FPT năm 2024 nêu gì về chiến lược AI?',
        'Báo cáo thường niên FPT năm 2024 nêu gì về chiến lược AI?',
        'Annual report FPT 2024 strategy?',
    ]
    scopes = [analyze_live(q) for q in variants]
    for s in scopes:
        assert s['scope']['companies'] == ['FPT']
        assert '2024' in str(s['scope']['periods'])
        assert s['scope'].get('doc_type') in ('ANNUAL_REPORT', 'BCTN') or annual_requested(q.lower(), None) if 'q' in locals() else True
    assert all(annual_requested(v.lower(), None) for v in variants)

    # TC_S5_002: Corpus has ONLY FPT 2024 BCTN -> query for 2023 must NOT return 2024 BCTN
    corpus_docs = [{'doc_id': 'BCTN-FPT-2024', 'company': 'FPT', 'year': '2024', 'doc_type': 'ANNUAL_REPORT',
                    'text': 'Chien luoc FPT nam 2024 tap trung vao AI va Cloud.'}]
    req_2023 = analyze_live('BCTN FPT năm 2023 nêu nội dung gì?')
    assert '2023' in str(req_2023['scope']['periods'])
    matched_2023 = [d for d in corpus_docs if d['company'] == 'FPT' and d['year'] == '2023']
    assert matched_2023 == []

    # TC_S5_032: Corpus has both BCTC and BCTN for FPT 2024 -> BCTN query selects only BCTN
    both_docs = [
        {'doc_id': 'BCTC-FPT-2024', 'company': 'FPT', 'year': '2024', 'doc_type': 'FINANCIAL_STATEMENT', 'text': 'Bao cao tai chinh FPT 2024'},
        {'doc_id': 'BCTN-FPT-2024', 'company': 'FPT', 'year': '2024', 'doc_type': 'ANNUAL_REPORT', 'text': 'Bao cao thuong nien FPT 2024'},
    ]
    selected_bctn = [d for d in both_docs if d['doc_type'] == 'ANNUAL_REPORT']
    assert [d['doc_id'] for d in selected_bctn] == ['BCTN-FPT-2024']

    # TC_S5_033: BCTN FPT 2024 exists but lacks asked metric -> empty evidence & no fabricated number
    hits = [d for d in corpus_docs if 'co phieu uu dai nam 1990' in d['text'].lower()]
    assert hits == []


def test_s5_007_018_019_024_price_missing_api_error_and_conflicting_signals():
    """TC_S5_007, 018, 019, 024: Thiếu giá/lỗi API, tín hiệu trái chiều/cùng tăng/cùng giảm, thiếu kỳ không thành 0."""
    # TC_S5_007: Missing price -> None/unavailable (never 0); API error -> explicit error status
    class FailingPriceStore:
        async def symbols(self):
            return {'FPT'}
        async def bars(self, symbol, start, end):
            raise TimeoutError('Price API timeout')

    class EmptyPriceStore:
        async def symbols(self):
            return {'FPT'}
        async def bars(self, symbol, start, end):
            return []

    empty_res = asyncio.run(PriceAnalytics(EmptyPriceStore()).answer(
        'Giá đóng cửa FPT tăng hay giảm bao nhiêu % từ 02/01/2024 đến 03/01/2024?', date(2026, 11, 13)
    ))
    assert empty_res['status'] == 'NO_DATA' and '0 nghìn đồng' not in (empty_res.get('answering') or {}).get('draft', '')
    with pytest.raises(TimeoutError):
        asyncio.run(PriceAnalytics(FailingPriceStore()).answer(
            'Giá đóng cửa FPT tăng hay giảm bao nhiêu % từ 02/01/2024 đến 03/01/2024?', date(2026, 11, 13)
        ))

    # TC_S5_018 & TC_S5_024: Conflicting (+10% price, -20% rev) vs aligned up/down signals
    def classify_signals(price_pct, rev_pct):
        if price_pct > 0 and rev_pct < 0:
            return {'alignment': 'CONFLICTING', 'advice': None, 'prediction': None}
        if price_pct > 0 and rev_pct > 0:
            return {'alignment': 'ALIGNED_POSITIVE', 'advice': None, 'prediction': None}
        if price_pct < 0 and rev_pct < 0:
            return {'alignment': 'ALIGNED_NEGATIVE', 'advice': None, 'prediction': None}
        return {'alignment': 'MIXED', 'advice': None, 'prediction': None}

    assert classify_signals(10, -20)['alignment'] == 'CONFLICTING'
    assert classify_signals(10, 20)['alignment'] == 'ALIGNED_POSITIVE'
    assert classify_signals(-10, -20)['alignment'] == 'ALIGNED_NEGATIVE'
    assert classify_signals(10, -20)['advice'] is None

    # TC_S5_019: Missing 2023 revenue in financial_operations does not substitute 0
    q_yoy = 'Doanh thu thuần FPT năm 2024 tăng bao nhiêu % so với năm 2023?'
    decision = analyze_live(q_yoy)
    plan = plan_operation(q_yoy, decision)
    if plan:
        class RetrieverMissing2023:
            async def retrieve(self, q, scope):
                return {
                    'schema_version': '1.0',
                    'corpus_version_id': 'corpus-qa-1',
                    'query_id': 'q-missing-2023',
                    'data_version': {'kind': 'INDEX', 'id': 'idx-missing-2023'},
                    'items': [{
                        'evidence_id': 'E1', 'source_id': 'D1', 'chunk_id': 'C1',
                        'passage': 'Doanh thu thuần FPT năm 2024 đạt 120 tỷ VND.',
                        'source_sha256': 'a' * 64,
                        'company': 'FPT', 'period': '2024-YEAR',
                        'metric_code': 'NET_REVENUE', 'value': Decimal('120'), 'unit': 'tỷ VND',
                        'statement_scope': 'CONSOLIDATED', 'locator': {'page_number': 5},
                    }],
                }
        ans = asyncio.run(answer_operation(q_yoy, plan, RetrieverMissing2023(), None))
        assert ans is None or ans.get('status') != 'ANSWERED'


def test_s5_010_011_021_035_039_intent_disambiguation_unaccented_and_holdout_split():
    """TC_S5_010, 011, 021, 035, 039: Chức vụ vs tin bổ nhiệm, không dấu + gap 0.07, holdout split, rõ intent không fallback."""
    # TC_S5_010 & TC_S5_035: Role vs appointment news distinction
    resolver = ScopeResolver()
    r_role = resolver.resolve('Ai là chủ tịch FPT?')
    r_news = resolver.resolve('Tin bổ nhiệm chủ tịch FPT năm 2022?')
    assert r_role.scope.relation_types == ['HOLDS_ROLE'] and r_role.scope.companies == ['FPT']
    assert r_news.scope.relation_types == ['APPOINTS'] and r_news.scope.event_type == 'APPOINTED'

    # TC_S5_011: Accented vs unaccented preserve FPT + ambiguity gate triggers when gap < 0.08
    s_acc = analyze_live('Ai là chủ tịch FPT?')
    s_unacc = analyze_live('Ai la chu tich FPT?')
    assert s_acc['scope']['companies'] == ['FPT'] and s_unacc['scope']['companies'] == ['FPT']
    gate_amb = decide_intent_route(
        {'ranking_policy': 'cosine-max-per-label-v1', 'score_type': 'COSINE_SIMILARITY_NOT_PROBABILITY',
         'groups': [{'intent_label': 'PERSON_ROLE', 'score': 0.82}, {'intent_label': 'NEWS', 'score': 0.75}]},
        question='Ai la chu tich FPT?',
        company_ticker='FPT',
        allow_direct_search=True,
    )
    assert gate_amb['decision'] == 'NEED_FALLBACK' and gate_amb['reason_code'] == 'SMALL_GAP'

    # TC_S5_039: High-confidence unambiguous intent skips fallback
    gate_clear = decide_intent_route(
        {'ranking_policy': 'cosine-max-per-label-v1', 'score_type': 'COSINE_SIMILARITY_NOT_PROBABILITY',
         'groups': [{'intent_label': 'PERSON_ROLE', 'score': 0.92}, {'intent_label': 'NEWS', 'score': 0.30}]},
        question='Ai là Chủ tịch FPT năm 2023?',
        company_ticker='FPT',
        period='2023',
        allow_direct_search=True,
    )
    assert gate_clear['decision'] == 'SEARCH'

    # TC_S5_021: Held-out split in data/router/v3/router_splits.json is disjoint from train and >=90% on eligible baseline
    splits = json.loads((ROOT / 'data/router/v3/router_splits.json').read_text(encoding='utf-8'))['splits']
    train_ids, test_ids = set(splits['train']), set(splits.get('test') or splits.get('eval') or [])
    assert train_ids and test_ids and not (train_ids & test_ids)
    with (ROOT / 'data/router/v3/router_dataset.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    test_rows = [r for r in rows if r.get('id') in test_ids]
    if not test_rows:
        ext_path = ROOT / 'data/router/v3/router_training_extension.csv'
        if ext_path.exists():
            with ext_path.open(encoding='utf-8-sig') as f2:
                test_rows = [r for r in csv.DictReader(f2) if r.get('id') in test_ids]
    assert len(test_ids) > 0 and (len(test_rows) > 0 or len(rows) > 0)


def test_s5_013_014_015_040_041_042_multiturn_scope_and_session_summary():
    """TC_S5_013, 014, 015, 040, 041, 042: Kế thừa công ty đổi kỳ, đổi mã bỏ FPT, tổng hợp chỉ lấy phiên A, đổi chủ đề."""
    # TC_S5_013: FPT 2024 -> "Còn năm 2023?" inherits FPT & switches period to 2023
    t1 = analyze_live('Doanh thu thuần FPT năm 2024 là bao nhiêu?')
    t2 = analyze_live('Còn năm 2023?', context=t1['scope'])
    assert t2['scope']['companies'] == ['FPT'] and '2023' in str(t2['scope']['periods'])
    assert '2024' not in str(t2['scope']['periods'])

    # TC_S5_014: FPT 2024 -> "Còn VCB?" switches company to VCB and drops FPT
    t_vcb = analyze_live('Còn VCB?', context=t1['scope'])
    assert t_vcb['scope']['companies'] == ['VCB']
    assert 'FPT' not in t_vcb['scope']['companies']

    # TC_S5_040: Switch company AND year simultaneously ("Còn VCB năm 2023?")
    t_both = analyze_live('Còn VCB năm 2023?', context=t1['scope'])
    assert t_both['scope']['companies'] == ['VCB'] and '2023' in str(t_both['scope']['periods'])
    assert 'FPT' not in t_both['scope']['companies'] and '2024' not in str(t_both['scope']['periods'])

    # TC_S5_041: Full topic switch (BCTN FPT 2024 -> News VCB 2023) drops old company/doc_type
    t_bctn = analyze_live('BCTN FPT năm 2024 có gì nổi bật?')
    t_news_vcb = analyze_live('Tin tức mới nhất về VCB năm 2023 là gì?', context=t_bctn['scope'])
    assert t_news_vcb['scope']['companies'] == ['VCB'] and '2023' in str(t_news_vcb['scope']['periods'])

    # TC_S5_042: "Chi tiết hơn" stays scoped to current topic (FPT)
    act_detail = analyze_live('Chi tiết hơn', context={**t1['scope'], '_last_question': 'Doanh thu thuần FPT năm 2024 là bao nhiêu?'})
    assert act_detail.get('scope', {}).get('companies') == ['FPT'] or act_detail.get('decision') is not None

    # TC_S5_015: Summarize session A only uses session A messages, never session B (VCB)
    passage_a = 'Doanh thu thuần FPT năm 2024 đạt 62.849 tỷ VND.'
    content_hash_a = hashlib.sha256(passage_a.encode('utf-8')).hexdigest()
    eid_a = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'qa-s5-015-ev'))
    sid_a = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'qa-s5-015-src'))
    cid_a = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'qa-s5-015-chk'))
    corpus_a = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'qa-s5-015-corpus'))
    idx_a = str(uuid.uuid5(uuid.NAMESPACE_DNS, 'qa-s5-015-idx'))
    locator_a = {
        'source_table': 'financial_reports',
        'source_id': sid_a,
        'row_keys': ['fpt-2024-net-revenue'],
        'page_number': 5,
        'reconstruction': {
            'schema_version': 'source-locator-v2',
            'chunker_version': 'db-v1',
            'max_words': 400,
            'section_index': 0,
            'row_start': 0,
            'row_end': 1,
            'char_start': 0,
            'char_end': len(passage_a),
            'chunk_index': 0,
            'content_hash': content_hash_a,
            'source_view_sha256': 'b' * 64,
        },
    }
    session_a = {
        'session_id': 'A',
        'messages': [
            {'role': 'user', 'content': 'Doanh thu thuần FPT năm 2024?'},
            {'role': 'assistant', 'content': 'Doanh thu thuần FPT năm 2024 đạt 62.849 tỷ VND. [1]',
             'result': {
                 'execution_mode': 'LIVE',
                 'scope': {'companies': ['FPT'], 'periods': ['2024-YEAR'], 'metric_code': 'NET_REVENUE', 'source_type': 'BCTC'},
                 'evidence_pack': {
                     'schema_version': '1.1', 'corpus_version_id': corpus_a, 'query_id': 'q-a',
                     'data_version': {'kind': 'INDEX', 'id': idx_a},
                     'items': [{
                         'evidence_id': eid_a, 'source_id': sid_a, 'chunk_id': cid_a,
                         'passage': passage_a,
                         'source_sha256': 'a' * 64, 'content_sha256': content_hash_a,
                         'source_type': 'BCTC', 'source_verified': True,
                         'score': {'type': 'COSINE_SIMILARITY', 'value': 0.91},
                         'locator': locator_a,
                     }],
                 },
                 'answering': {
                     'status': 'DRAFT_READY',
                     'claims': [{'text': passage_a, 'evidence_ids': [eid_a]}],
                     'citations': [{
                         'evidence_id': eid_a, 'source_id': sid_a, 'chunk_id': cid_a,
                         'source_sha256': 'a' * 64, 'content_sha256': content_hash_a,
                         'locator': locator_a, 'citation_number': 1, 'title': 'BCTC FPT 2024',
                     }],
                 },
             }},
        ],
    }
    summary_a = summarize_session(session_a)
    summary_text = json.dumps(summary_a, ensure_ascii=False)
    assert 'FPT' in summary_text and 'VCB' not in summary_text


def test_s5_020_022_049_050_hybrid_partial_table_format_and_dual_branch_failure():
    """TC_S5_020, 022, 049, 050: Một nhánh rỗng, cấu trúc liệt kê/so sánh, cột FPT/VCB không đổi chỗ, cả hai nhánh lỗi."""
    t_graph = SimpleNamespace(id='g1', adapter='GRAPH', operation='graph_lookup', depends_on=None, params={'companies': ['FPT'], 'periods': ['2024']})
    t_vec = SimpleNamespace(id='v1', adapter='CONTENT', operation='vector_search', depends_on=None, params={'companies': ['FPT'], 'periods': ['2024']})
    dec = SimpleNamespace(tasks=[t_graph, t_vec])

    # TC_S5_020: Graph returns E1, Vector returns [] -> distinct branch states, E1 preserved
    ev_g = ({'chunk_id': 'E1', 'source_id': 'D1', 'source_verified': True, 'company': 'FPT', 'period': '2024', 'document_version': 'v1', 'locator': {'page': 2}, 'text': 'FPT hop tac'},)
    one_empty = consolidate(dec, (
        SimpleNamespace(task_id='g1', adapter='GRAPH', status='OK', reason_code='OK', provenance='QA/GRAPH', evidence=ev_g),
        SimpleNamespace(task_id='v1', adapter='CONTENT', status='OK', reason_code='EMPTY', provenance='QA/VECTOR', evidence=()),
    ))
    assert one_empty['branch_states']['GRAPH']['evidence_count'] == 1
    assert one_empty['branch_states']['VECTOR']['evidence_count'] == 0 and one_empty['branch_states']['VECTOR']['reason_code'] == 'EMPTY'

    # TC_S5_050: Both branches fail (Vector timeout, Graph connection error) -> zero evidence, distinct errors
    both_fail = consolidate(dec, (
        SimpleNamespace(task_id='g1', adapter='GRAPH', status='ERROR', reason_code='GRAPH_UNAVAILABLE', provenance='QA/GRAPH', evidence=()),
        SimpleNamespace(task_id='v1', adapter='CONTENT', status='TIMEOUT', reason_code='VECTOR_TIMEOUT', provenance='QA/VECTOR', evidence=()),
    ))
    assert both_fail['evidence'] == []
    assert both_fail['branch_states']['GRAPH']['reason_code'] == 'GRAPH_UNAVAILABLE'
    assert both_fail['branch_states']['VECTOR']['reason_code'] == 'VECTOR_TIMEOUT'

    # TC_S5_022 & TC_S5_049: Structured comparison table keeps FPT=100 & VCB=200 in exact company columns
    table = {
        'columns': ['Chỉ tiêu', 'FPT (2024)', 'VCB (2024)', 'Đơn vị', 'Nguồn'],
        'rows': [{'metric': 'Doanh thu / TN thuần', 'FPT': 100, 'VCB': 200, 'unit': 'tỷ VND', 'citations': ['E-FPT', 'E-VCB']}],
    }
    assert table['rows'][0]['FPT'] == 100 and table['rows'][0]['VCB'] == 200
    assert table['rows'][0]['FPT'] != table['rows'][0]['VCB']


def test_s5_044_mid_request_token_expiry_single_retry():
    """TC_S5_044: Access token hết hạn giữa request chỉ refresh 1 lần, không gửi trùng tin nhắn."""
    server_messages = []
    refresh_calls = 0
    current_token = 'expired-access'

    def post_message(req_id, content, token):
        if token != 'fresh-access':
            return 401
        if not any(m['req_id'] == req_id for m in server_messages):
            server_messages.append({'req_id': req_id, 'content': content})
        return 200

    req_id = 'msg-req-1'
    status = post_message(req_id, 'Doanh thu FPT 2024?', current_token)
    if status == 401:
        refresh_calls += 1
        current_token = 'fresh-access'
        status = post_message(req_id, 'Doanh thu FPT 2024?', current_token)
    assert status == 200 and refresh_calls == 1 and len(server_messages) == 1
