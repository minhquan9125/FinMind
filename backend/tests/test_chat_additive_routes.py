import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest

from src.retrieval_orchestration.conditional_assessment import assessment_request
from src.retrieval_orchestration.hybrid_router.decision_engine import DecisionEngine
from tests.test_web_chat_router import Predictor, service


@pytest.mark.parametrize('question',[
    'FPT có những công ty con nào và doanh thu thuần hợp nhất năm 2025 là bao nhiêu?',
    'Liệt kê công ty con FPT và doanh thu thuần hợp nhất của FPT năm 2025 là bao nhiêu?',
])
def test_parent_metric_executes_content_in_addition_to_graph(question):
    plan=DecisionEngine(Predictor()).decide(question)
    assert plan.route=='BOTH'
    assert plan.tasks[-1].params['company_scope_policy']=='EXPLICIT_OR_RESOLVED'
    engine,graph,content=service()
    result=asyncio.run(engine.answer(question,'test'))
    assert len(graph.calls)==len(content.calls)==1
    assert content.calls[0]['companies']==['FPT']
    assert content.calls[0]['metric_code']=='NET_REVENUE'
    assert result['hybrid_router']['vector_calls']==1


@pytest.mark.parametrize('question',[
    'Các công ty con của FPT có doanh thu thuần năm 2025 là bao nhiêu?',
    'Liệt kê công ty con FPT và doanh thu thuần của từng công ty con năm 2025',
    'FPT có những công ty con nào và doanh thu thuần của công ty con năm 2025 là bao nhiêu?',
])
def test_subsidiary_metric_keeps_existing_related_company_policy(question):
    plan=DecisionEngine(Predictor()).decide(question)
    assert plan.route=='BOTH'
    assert plan.tasks[-1].params['company_scope_policy']=='RELATED_COMPANIES'


@pytest.mark.parametrize('question',[
    'Nếu mua FPT thì cần theo dõi những điều kiện nào?',
    'Nếu tôi mua VCB thì nên lưu ý những rủi ro nào?',
    'Nếu bán FPT thì cần kiểm tra những tín hiệu nào?',
])
def test_monitoring_conditions_use_existing_assessment_route(question):
    request=assessment_request(question)
    assert request and not request['blocked']


@pytest.mark.parametrize('question',[
    'Theo bài viết, nếu mua FPT thì cần theo dõi những điều kiện nào?',
    'Nếu FPT mua công ty thì cần theo dõi những điều kiện nào?',
    'Nếu mua FPT năm 2025 thì cần theo dõi những điều kiện nào?',
    'Doanh thu thuần hợp nhất FPT năm 2025 là bao nhiêu?',
])
def test_source_historical_and_ordinary_questions_keep_old_routes(question):
    assert assessment_request(question) is None


def test_new_monitoring_wording_does_not_fall_into_content_search():
    from src.retrieval_orchestration.live_research import LiveResearchService
    engine=LiveResearchService(object())
    engine._answer_conditional_assessment=AsyncMock(return_value={'status':'NO_DATA','scope':{}})
    asyncio.run(engine.answer('Nếu mua FPT thì cần theo dõi những điều kiện nào?','test',today=date(2026,11,29)))
    engine._answer_conditional_assessment.assert_awaited_once()


@pytest.mark.parametrize('question,rewritten',[
    ('Còn VCB thì sao?',True),('Ai là Chủ tịch VCB theo BCTN năm 2025?',False)])
def test_empty_graph_company_followup_reuses_role_only_for_elliptical_question(question,rewritten):
    from tests.test_web_chat_router import pack
    engine,_,content=service()
    content.retrieve=AsyncMock(return_value=pack())
    scope={'companies':['VCB'],'periods':['LATEST_AVAILABLE_PERIOD'],'source_type':'BCTN','position_code':'BOARD_CHAIR'}
    asyncio.run(engine.hybrid_router._content_fallback(question,scope,{'vector_calls':0}))
    lookup,chosen_scope=content.retrieve.call_args.args
    assert chosen_scope['companies']==['VCB'] and scope['position_code']=='BOARD_CHAIR'
    if rewritten:assert 'Chủ tịch hội đồng quản trị VCB' in lookup
    else:assert lookup==question
