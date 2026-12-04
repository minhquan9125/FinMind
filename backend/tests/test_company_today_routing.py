import asyncio
from datetime import date

import pytest

from src.retrieval_orchestration.live_research import analyze_live
from tests.test_market_dialogue import engine


TODAY = date(2026, 12, 3)
STALE_BOARD = {'companies': ['VCB'], 'source_type': 'BCTC', 'periods': ['CURRENT'],
               'position_code': 'BOARD_CHAIR', 'topic': 'COMPANY_MEMBERS',
               '_hybrid_context': {'companies': ['VCB'], 'position_code': 'BOARD_CHAIR'}}


@pytest.mark.parametrize('question', ['fpt hôm nay', 'FPT hiện tại?', 'FPT mới nhất',
                                     'vcb hôm nay', 'CMG hnay'])
@pytest.mark.parametrize('context', [None, STALE_BOARD])
def test_company_current_needs_subject_not_board(question, context):
    result = analyze_live(question, context, today=TODAY)
    assert result['reason_code'] == 'AMBIGUOUS_MARKET_SUBJECT'
    assert result['decision'] == 'ASK_CLARIFICATION'
    assert 'giá cổ phiếu' in result['message'] and 'tin tức' in result['message']
    assert not any(k in result['scope'] for k in ('position_code', '_hybrid_context', 'metric_code'))


@pytest.mark.parametrize('prior_question,source', [('giá VCB hôm nay', 'PRICE'),
                                                ('tin tức VCB hôm nay', 'NEWS')])
def test_explicit_market_context_continues_with_new_company_and_today(prior_question, source):
    previous = analyze_live(prior_question, today=date(2026, 12, 2))['scope']
    result = analyze_live('FPT hôm nay', previous, today=TODAY)
    assert result['decision'] == 'MARKET_LOOKUP'
    assert result['scope']['companies'] == ['FPT']
    assert result['scope']['source_type'] == source
    assert result['scope']['_market_request']['day'] == TODAY.isoformat()


def test_web_service_clarifies_before_graph_model_and_legacy_routes():
    async def forbidden(*args, **kwargs):
        raise AssertionError('ambiguous request reached a retrieval/model route')

    async def run():
        service = engine()
        service._classify_intent = forbidden
        service.route_runner = forbidden
        service.hybrid_router = type('Router', (), {'answer': forbidden})()
        result = await service.answer('fpt hôm nay', 'test', STALE_BOARD, today=TODAY)
        assert result['status'] == 'ASK_CLARIFICATION'
        assert result['scope']['companies'] == ['FPT']
        assert result['evidence_pack'] is None
        selected = analyze_live('Giá FPT hôm nay', result['scope'], today=TODAY)
        assert selected['scope']['source_type'] == 'PRICE'
    asyncio.run(run())


def test_explicit_leadership_question_still_is_not_market_ambiguity():
    assert analyze_live('Chủ tịch FPT hiện tại là ai?', today=TODAY)['reason_code'] != 'AMBIGUOUS_MARKET_SUBJECT'


@pytest.mark.parametrize('prior_question,source', [('giá VCB hôm nay', 'PRICE'),
                                                ('tin tức VCB hôm nay', 'NEWS')])
def test_web_followup_never_switches_market_subject_to_people(prior_question, source):
    async def forbidden(*args, **kwargs):
        raise AssertionError('market follow-up reached graph')

    async def run():
        service = engine()
        service.hybrid_router = type('Router', (), {'answer': forbidden})()
        previous = analyze_live(prior_question, today=TODAY)['scope']
        result = await service.answer('FPT hôm nay', 'test', previous, today=TODAY)
        assert result['scope']['companies'] == ['FPT']
        assert result['scope']['source_type'] == source
    asyncio.run(run())
