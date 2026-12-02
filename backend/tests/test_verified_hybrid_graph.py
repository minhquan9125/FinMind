import asyncio
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from src.retrieval_orchestration.hybrid_router.verified_graph import VerifiedPersonnelAdapter

@pytest.mark.asyncio
async def test_hybrid_personnel_reuses_verified_current_corpus():
    scopes=[]
    async def retrieve(scope):
        scopes.append(scope)
        return dict(corpus_version_id='current',data_version={'id':'index'},items=[dict(
            chunk_id='chunk',source_id='document',locator={'page':1},passage='Exact source',
            source_sha256='a',content_sha256='b',source_verified=True)]),[dict(
            graph_version_id='graph',relation_id='role',relation_type='HOLDS_ROLE',
            subject='Person',object='FPT',evidence_ids=['chunk'],position='Chairman')]
    fallback=Mock(calls=[])
    adapter=VerifiedPersonnelAdapter(fallback,retrieve,asyncio.get_running_loop())
    task=SimpleNamespace(id='task',adapter='GRAPH',operation='find_relationships',params={'companies':['FPT'],'position_code':'CHAIRMAN'})
    result=await asyncio.to_thread(adapter.execute,task)
    assert result.status=='OK' and result.evidence[0]['corpus_id']=='current'
    assert result.evidence[0]['quote']=='Exact source'
    assert scopes[0].periods==('LATEST_AVAILABLE_PERIOD',)
    fallback.execute.assert_not_called()

@pytest.mark.asyncio
async def test_source_failure_cannot_fall_back_to_unverified_personnel():
    async def retrieve(scope):raise ValueError('private source error')
    fallback=Mock(calls=[])
    adapter=VerifiedPersonnelAdapter(fallback,retrieve,asyncio.get_running_loop())
    task=SimpleNamespace(id='task',adapter='GRAPH',operation='find_relationships',params={'relation_types':['HOLDS_ROLE']})
    result=await asyncio.to_thread(adapter.execute,task)
    assert result.status=='SYSTEM_UNAVAILABLE' and not result.evidence
    assert 'private' not in str(result)
    fallback.execute.assert_not_called()

def test_other_relationships_keep_the_existing_adapter():
    fallback=Mock(calls=[])
    adapter=VerifiedPersonnelAdapter(fallback,None,None)
    task=SimpleNamespace(adapter='GRAPH',operation='find_subsidiaries',params={})
    assert adapter.execute(task)==fallback.execute.return_value

def test_latest_personnel_keeps_source_scope_instead_of_financial_report_coverage():
    from src.retrieval_orchestration.hybrid_router.decision_engine import DecisionEngine
    predictor=SimpleNamespace(model_version='test',predict=lambda q:(1.0,0.0))
    adapter=VerifiedPersonnelAdapter(SimpleNamespace(calls=[]),None,None)
    engine=DecisionEngine(predictor,graph_adapter=adapter,period_resolver=lambda task:['2025'])
    latest=engine.decide('Ai là Chủ tịch FPT?')
    assert latest.tasks[0].params['periods']==['LATEST_AVAILABLE_PERIOD']
    assert latest.tasks[0].params['period_resolution_required'] is False
    historical=engine.decide('Ai là Chủ tịch FPT năm 2025?')
    assert historical.tasks[0].params['periods']==['2025']
