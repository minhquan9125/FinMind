import json
from decimal import Decimal

import pytest

from src.financial.health_db import _resolve_quarter_basis
from src.retrieval_orchestration.yoy_question import NAMES, corpus_question, render_yoy, yoy_request

SYMBOLS = {'FPT', 'CMG', 'VCB'}
CONTEXT = {'companies': ['FPT']}


@pytest.mark.parametrize('text,metrics', [
    ('so sánh lợi nhuận với năm ngoái', ['profit']),
    ('doanh thu tăng hay giảm so với cùng kỳ', ['revenue']),
    ('so sánh tổng tài sản và nợ phải trả với năm ngoái', ['assets', 'liabilities']),
    ('so với 2025 xem', list(NAMES)),
    ('so sánh với năm ngoái', list(NAMES)),
    ('so sánh đi', list(NAMES)),
    ('so sánh lợi nhuận FPT', ['profit'])])
def test_named_metric_alone_and_bare_comparison_uses_the_representative_set(text, metrics):
    request = yoy_request(text, CONTEXT, SYMBOLS)
    assert request['symbol'] == 'FPT' and request['metrics'] == metrics


@pytest.mark.parametrize('text', [
    'so sánh FPT và CMG', 'so sánh với CMG và VCB', 'so sánh giá với năm ngoái', 'lợi nhuận quý 2/2025 so với quý 1/2025',
    'so sánh lợi nhuận 2025 so với 2024', 'so sánh lợi nhuận trước thuế với năm ngoái', 'lợi nhuận năm 2025',
    'so sánh hội đồng quản trị', 'phân tích fpt'])
def test_other_questions_keep_their_paths(text):
    assert yoy_request(text, CONTEXT, SYMBOLS) is None


def test_no_company_is_not_guessed():
    assert yoy_request('so sánh với năm ngoái', {}, SYMBOLS) is None


COMPARISON = {'symbol': 'FPT', 'industry': 'TECH', 'period': '2026-Q3', 'metrics': {
    'revenue': {'current': '13754159003395', 'prior': '17204521225302', 'change_percent': '-20.0550',
                'title': 'BCTC Hợp nhất quý 3 năm 2026', 'page': 7},
    'profit': {'current': '2729313537249', 'prior': '2901545752650', 'change_percent': None}}}


def test_answer_shows_both_numbers_and_hides_an_unproven_percentage():
    text = render_yoy('FPT', COMPARISON, ['revenue', 'profit', 'assets'])
    assert 'Doanh thu thuần: 13.754,2 tỷ đồng, cùng kỳ 17.204,5 tỷ đồng (giảm 20,1%)' in text
    assert 'Lợi nhuận sau thuế: 2.729,3 tỷ đồng, cùng kỳ 2.901,5 tỷ đồng; chưa tính' in text
    assert 'Tổng tài sản: chưa có đủ số liệu' in text
    assert 'trang 7' in text


def test_a_year_that_is_not_last_year_is_left_to_the_other_paths():
    assert render_yoy('FPT', COMPARISON, ['profit'], 2025)
    assert render_yoy('FPT', COMPARISON, ['profit'], 2023) is None


def _record(period, value, basis=None):
    return dict(symbol='FPT', section='INCOME_STATEMENT', code='NET_REVENUE', period_code=period, value=Decimal(value),
                scale=1, locator_json={'period_basis': basis} if basis else {})


@pytest.mark.parametrize('snippet,status,prior_basis,expected', [
    ('Doanh thu thuần 10 23 13.754.159.003.395 17.204.521.225.302 40.022.659.671.368', 'PARTIAL', 'QUARTER', 'QUARTER'),
    # The row is cumulative: last year's standalone quarter is not printed beside it.
    ('Doanh thu thuần 10 23 13.754.159.003.395 49.887.375.207.828', 'PARTIAL', 'QUARTER', None),
    ('Doanh thu thuần 10 23 13.754.159.003.395 17.204.521.225.302', 'MISMATCH', 'QUARTER', None),
    ('Doanh thu thuần 10 23 13.754.159.003.395 17.204.521.225.302', 'PARTIAL', None, None)])
def test_quarter_basis_needs_last_years_proven_quarter_printed_beside_it(snippet, status, prior_basis, expected):
    evidence = json.dumps([{'metric': 'NET_REVENUE', 'page': 7, 'snippet': snippet}])
    rows = [dict(v_status=status, v_evidence=evidence), dict(v_status='PARTIAL', v_evidence='[]')]
    records = [_record('2026-Q3', '13754159003395'), _record('2025-Q3', '17204521225302', prior_basis)]
    _resolve_quarter_basis(rows, records)
    assert records[0]['locator_json'].get('period_basis') == expected


def test_stepping_back_to_a_comparable_period_is_said():
    text = render_yoy('VCB', {**COMPARISON, 'symbol': 'VCB', 'period': '2025', 'newest': '2026-Q3'}, ['revenue'], 2025)
    assert text.startswith('Số liệu quý 3/2026 của VCB chưa xác nhận đủ')
    assert 'năm 2025 so với cùng kỳ năm trước (năm 2024)' in text


def test_without_a_verified_pair_the_report_text_compares_full_years():
    empty = {'current': None, 'prior': None, 'change_percent': None}
    comparison = {'period': '2026-Q3', 'industry': 'BANK', 'metrics': dict.fromkeys(NAMES, empty)}
    assert corpus_question({'symbol': 'VCB', 'metrics': list(NAMES)}, comparison) == \
        'Lợi nhuận sau thuế VCB năm 2025 so với năm 2024'
    assert corpus_question({'symbol': 'FPT', 'metrics': ['profit']}, COMPARISON) is None
