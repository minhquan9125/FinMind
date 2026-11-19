"""CASH_FLOW facts may use only metadata proved for their own statement."""
from datetime import date

from backend.src.financial.health_db import _merge, _source_page


def _row(**changes):
    row = dict(v_status='VERIFIED', section='CASH_FLOW', code='CASH_FLOW_OPERATING',
               unit_status='VERIFIED', v_scope='CONSOLIDATED', period_basis='STANDALONE_QUARTER',
               period_start=date(2025, 7, 1), period_end=date(2025, 9, 30),
               fiscal_year_end='12-31', fiscal_label_convention='CALENDAR',
               comparison_basis='AS_REPORTED', v_checks={}, v_evidence=[])
    row.update(changes)
    return row


def test_cash_flow_does_not_borrow_income_statement_verification():
    locator = {'unit_status': 'VERIFIED', 'period_basis': 'QUARTER',
               'statement_scope': 'CONSOLIDATED', 'comparison_basis': 'AS_REPORTED'}
    _merge(_row(), locator)
    assert locator.get('unit_status') != 'VERIFIED'
    assert locator.get('period_basis') is None
    assert locator.get('statement_scope') is None


def test_cash_flow_merges_its_own_evidence_and_basis():
    locator = {}
    checks = {'CASH_FLOW_OPERATING': {'result': 'FOUND', 'unit_matches_page': True},
              'period_basis_by_section': {'CASH_FLOW': 'STANDALONE_QUARTER'},
              'comparison': {'CASH_FLOW_OPERATING': 'AS_REPORTED'}}
    _merge(_row(v_checks=checks, v_evidence=[{'metric': 'CASH_FLOW_OPERATING', 'page': 12}]), locator)
    assert locator['unit_status'] == 'VERIFIED'
    assert locator['period_basis'] == 'QUARTER'
    assert locator['statement_scope'] == 'CONSOLIDATED'
    assert locator['comparison_basis'] == 'AS_REPORTED'


def test_source_page_matches_only_the_requested_metric():
    evidence = [{'metric': 'PROFIT_AFTER_TAX', 'page': 7},
                {'metric': 'CASH_FLOW_OPERATING', 'page': 12}]
    assert _source_page(evidence, 'CASH_FLOW_OPERATING') == 12
    from_json = _source_page('[{"metric":"CASH_FLOW_OPERATING","page":12}]', 'CASH_FLOW_OPERATING')
    assert from_json == 12 and type(from_json) is int
    assert _source_page(evidence, 'NET_REVENUE') is None


def test_cash_flow_restatement_does_not_change_income_comparison():
    locator = {}
    checks = {'comparison': {'NET_REVENUE': 'AS_REPORTED', 'CASH_FLOW_OPERATING': 'RESTATED'}}
    _merge(_row(section='INCOME_STATEMENT', code='NET_REVENUE',
                comparison_basis='RESTATED', v_checks=checks), locator)
    assert locator['comparison_basis'] == 'AS_REPORTED'
    assert locator.get('reported_comparison_basis') is None
