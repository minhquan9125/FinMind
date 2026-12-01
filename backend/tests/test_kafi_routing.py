import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import pytest
from src.retrieval_orchestration.live_research import analyze_live, LiveResearchService

QUESTION = 'Kafi chốt ngày chào bán bao nhiêu triệu cổ phiếu ra công chúng?'
OLD = dict(companies=['FPT'], source_type='BCTN', periods=['2025'],
           _annual_question='FPT chiến lược 2025', _article_urls=['https://example.org/fpt'])


@pytest.mark.parametrize('context', [None, OLD])
@pytest.mark.parametrize('name', ['Kafi', 'KAI', 'Chứng khoán Kafi'])
def test_kafi_replaces_previous_company_and_report_filters(context, name):
    result = analyze_live(QUESTION.replace('Kafi', name), context, today=date(2026,11,27))
    assert result['decision'] == 'MARKET_LOOKUP'
    assert result['scope']['source_type'] == 'NEWS'
    assert result['scope']['companies'] == ['KAI']
    assert '_annual_question' not in result['scope']
    assert '_article_urls' not in result['scope']
    assert OLD['companies'] == ['FPT']


def test_service_dispatches_kafi_news_with_kai_instead_of_fpt():
    stored = AsyncMock(return_value={'items':[]})
    graph = SimpleNamespace(answer=AsyncMock(side_effect=AssertionError('Not a graph question')))
    with patch('src.retrieval_orchestration.stored_news.latest_news', stored):
        result = asyncio.run(LiveResearchService(object(), hybrid_router=graph).answer(QUESTION, 'test', OLD))
    assert result['reason_code'] == 'NO_STORED_NEWS'
    assert stored.call_args.args[1]['companies'] == ['KAI']
    graph.answer.assert_not_called()
