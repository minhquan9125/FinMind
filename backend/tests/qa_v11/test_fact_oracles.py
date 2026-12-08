"""Independent numerical and period oracles with the workbook's exact values."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
import asyncio
from uuid import UUID, uuid5, NAMESPACE_URL

from src.financial.company_facts import build_periods
from src.documents.db_chunking import financial_documents, chunk_document
from src.b1_answering.core.policy import Budget, Limits
from src.retrieval_orchestration.financial_operations import plan_operation, answer_operation
from src.retrieval_orchestration.live_research import analyze_live


def fact(period, value, *, unit='tỷ VND', year=2024, quarter=None, scope='CONSOLIDATED'):
    return dict(period_code=period, period_type='QUARTER' if quarter else 'YEAR',
                fiscal_year=year, quarter=quarter, end_date=date(year, quarter * 3 if quarter else 12, 28),
                published_at=None, code='NET_REVENUE', value=Decimal(value), unit=unit,
                v_status='VERIFIED', statement_scope=scope)


def test_fpt_annual_100_and_q1_20_keep_units_and_periods():
    rows = [fact('2024-YEAR', '100'), fact('2024-Q1', '20', quarter=1)]
    original = deepcopy(rows)
    periods = {row['period']: row for row in build_periods(rows, 'TECH')}
    assert set(periods) == {'2024-YEAR', '2024-Q1'}
    for code, value in [('2024-YEAR', 100), ('2024-Q1', 20)]:
        assert periods[code]['facts']['revenue'] == {'value': value, 'unit': 'tỷ VND', 'status': 'VERIFIED'}
    assert rows == original


def test_annual_100_never_uses_q4_30():
    rows = [fact('2024-Q4', '30', quarter=4), fact('2024-YEAR', '100')]
    periods = {row['period']: row for row in build_periods(rows, 'TECH')}
    assert periods['2024-YEAR']['facts']['revenue']['value'] == 100
    assert periods['2024-Q4']['facts']['revenue']['value'] == 30
    assert periods['2024-YEAR']['facts']['revenue']['unit'] == 'tỷ VND'
    assert periods['2024-YEAR']['type'] == 'YEAR'
    assert periods['2024-Q4']['quarter'] == 4


def test_annual_growth_100_to_120_is_twenty_percent_without_quarter_mix():
    rows = [fact('2023-YEAR', '100', year=2023), fact('2024-YEAR', '120'),
            fact('2024-Q1', '20', quarter=1)]
    periods = {row['period']: row for row in build_periods(rows, 'TECH')}
    assert abs(periods['2024-YEAR']['facts']['revenueYoy']['value'] - .2) < 1e-12
    assert 'revenueYoy' not in periods['2024-Q1']['facts']
    assert 'revenueYoy' not in periods['2023-YEAR']['facts']


def test_zero_base_year_never_creates_infinite_growth():
    periods = {row['period']: row for row in build_periods([
        fact('2023-YEAR', '0', year=2023), fact('2024-YEAR', '120'),
    ], 'TECH')}
    assert periods['2023-YEAR']['facts']['revenue']['value'] == 0
    assert periods['2024-YEAR']['facts']['revenue']['value'] == 120
    assert 'revenueYoy' not in periods['2024-YEAR']['facts']


def test_missing_base_year_does_not_become_zero():
    periods = build_periods([fact('2024-YEAR', '120')], 'TECH')
    assert len(periods) == 1 and periods[0]['period'] == '2024-YEAR'
    assert periods[0]['facts']['revenue']['value'] == 120
    assert 'revenueYoy' not in periods[0]['facts']


def test_mixed_companies_in_same_document_are_rejected():
    first = dict(report_id='D1', period_code='2024-YEAR', symbol='FPT', company_name='FPT',
                 statement_scope='CONSOLIDATED', section='INCOME_STATEMENT', code='NET_REVENUE',
                 canonical_name='Doanh thu thuần', observation_id='o1', value=100, unit='VND')
    wrong = {**first, 'symbol': 'VCB', 'company_name': 'Vietcombank', 'observation_id': 'o2'}
    import pytest
    with pytest.raises(ValueError, match='symbol'):
        financial_documents([first, wrong], renderer_version='db-financial-v3')


def test_five_table_rows_keep_header_ids_and_source_locators():
    rows = [dict(report_id='D1', period_code='2024-YEAR', symbol='FPT', company_name='FPT',
                 statement_scope='CONSOLIDATED', section='INCOME_STATEMENT', code=f'QA_{index}',
                 canonical_name=f'Dòng doanh thu {index}', observation_id=f'row-{index}',
                 value=index * 10, unit='VND') for index in range(1, 6)]
    docs = financial_documents(rows, renderer_version='db-financial-v3')
    chunks = chunk_document(docs[0], max_words=50)
    assert chunks and all(chunk.text.strip() for chunk in chunks)
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    assert {key for chunk in chunks for key in chunk.locator['row_keys']} == {row['observation_id'] for row in rows}
    for row in rows:
        matching = [chunk for chunk in chunks if row['observation_id'] in chunk.locator['row_keys']]
        assert len(matching) == 1
        assert row['canonical_name'] in matching[0].text
        assert 'FPT' in matching[0].text and '2024' in matching[0].text


class FinancialFixtureReader:
    def __init__(self, values):
        self.values = values
        self.calls = []

    async def retrieve(self, question, scope):
        self.calls.append(deepcopy(scope))
        period = scope['periods'][0]
        value = self.values.get(period)
        pack = dict(schema_version='1.1', query_id=str(uuid5(NAMESPACE_URL, question + period)),
                    corpus_version_id=str(UUID(int=701)),
                    data_version={'kind': 'INDEX', 'id': str(UUID(int=702))}, items=[])
        if value is None:
            return pack
        document = financial_documents([dict(
            report_id='FPT-' + period, period_code=period, symbol='FPT', company_name='FPT',
            statement_scope='CONSOLIDATED', section='INCOME_STATEMENT',
            code='NET_REVENUE', canonical_name='Doanh thu thuần', observation_id='qa-' + period,
            value=Decimal(value), unit='VND',
        )], renderer_version='db-financial-v3')[0]
        chunk = chunk_document(document)[0]
        pack['items'] = [dict(evidence_id=chunk.chunk_id, chunk_id=chunk.chunk_id,
                              source_id=document.document_id, source_type='BCTC', source_verified=True,
                              source_sha256='a' * 64, content_sha256=chunk.content_hash,
                              passage=chunk.text, title='FPT ' + period, locator=chunk.locator,
                              score={'type': 'RRF', 'value': 1.0})]
        return pack


def growth(values):
    question = 'Doanh thu thuần FPT năm 2024 tăng bao nhiêu phần trăm so với năm 2023?'
    plan = plan_operation(question, analyze_live(question))
    assert plan is not None, 'Câu hỏi tăng trưởng rõ kỳ phải có kế hoạch đối chiếu.'
    reader = FinancialFixtureReader(values)
    result = asyncio.run(answer_operation(question, plan, reader, Budget(Limits.load())))
    return result, reader


def test_growth_answer_100_to_120_has_twenty_percent_and_citations():
    result, reader = growth({'2023': '100000000000', '2024': '120000000000'})
    assert {scope['periods'][0] for scope in reader.calls} == {'2023', '2024'}
    answer = result['answering']
    assert answer['status'] == 'DRAFT_READY'
    assert '20%' in answer['draft'] or '20.00%' in answer['draft'] or '20,00%' in answer['draft']
    assert len(answer['citations']) == 2
    assert answer['budget']['calls_used'] == 0


def test_growth_answer_zero_base_explains_undefined_percentage():
    result, _ = growth({'2023': '0', '2024': '120000000000'})
    answer = result.get('answering') or {}
    text = answer.get('draft', result.get('message', '')).lower()
    assert 'infinity' not in text and 'inf%' not in text
    assert ('không tính' in text or 'không thể' in text) and ('0' in text or 'không' in text)
    assert len(answer.get('citations', [])) == 2
