"""A normalized public display quote must keep its real source through chat citations."""
import asyncio

import pytest

from src.b1_answering.evidence.citations import CitationError, prepare_evidence
from src.b1_answering.evidence.market_contract import feed_pack
from src.retrieval_orchestration.market_research import MarketResearch
from src.retrieval_orchestration.live_research import LiveResearchService
from backend.tests.test_market_research import Live, Repository, NOW, quote, scope


@pytest.mark.parametrize('symbol', 'VCB BID CTG MBB TCB FPT CMG ELC ITD ICT'.split())
def test_shared_js_price_is_converted_once_and_cites_real_provider(symbol):
    payload = quote(close='49.5')
    payload['symbol'] = symbol
    payload['source'] = payload['bars'][0]['source'] = 'vnstock_js_vci'
    bridge = MarketResearch(Repository(), services=lambda:(Live(payload),None), now=lambda:NOW)
    result = asyncio.run(bridge.lookup(scope('giá '+symbol+' hiện tại')))
    assert result['status'] == 'PRICE_READY'
    assert '49,500 VND' in result['draft']
    item = result['evidence_pack']['items'][0]
    assert item['snapshot']['provider'] == 'vnstock_js_vci'
    assert 'Vietcap' in item['title'] and 'KBS' not in item['title']
    assert prepare_evidence(result['evidence_pack'])


def test_cached_js_quote_without_unit_or_live_proof_still_fails_closed():
    payload=quote(close='49500');payload.pop('live')
    payload['source']=payload['bars'][0]['source']='vnstock_js_vci'
    bridge=MarketResearch(Repository(),services=lambda:(Live(payload),None),now=lambda:NOW)
    result=asyncio.run(bridge.lookup(scope('giá VCB hiện tại')))
    assert result['reason_code']=='PRICE_UNIT_UNVERIFIED'


def test_mixed_source_cannot_borrow_overlay_scale():
    payload=quote();payload['source']='vnstock_js_vci'
    result=asyncio.run(MarketResearch(Repository(),services=lambda:(Live(payload),None),now=lambda:NOW)
                       .lookup(scope('giá VCB hiện tại')))
    assert result['reason_code']=='PRICE_UNIT_UNVERIFIED'


def test_unknown_provider_cannot_create_price_citation():
    with pytest.raises(CitationError):
        feed_pack([dict(kind='PRICE',provider='unknown_feed',symbol='VCB',observed_at=NOW.isoformat(),
                        trading_day=NOW.date().isoformat(),price_vnd='49500')])


def test_js_historical_vnd_unit_is_not_multiplied_again():
    payload=quote(day='2026-10-22',close='49500');payload.pop('live')
    payload['source']=payload['bars'][0]['source']='vnstock_js_vci'
    payload['bars'][0]['price_unit']='VND'
    class History(Live):
        def stock_history(self, symbol): return self.payload
    bridge=MarketResearch(Repository(),services=lambda:(History(payload),None),now=lambda:NOW)
    request={'source_type':'PRICE','companies':['VCB'],'_market_request':{'day':'2026-10-22'}}
    result=asyncio.run(bridge.lookup(request))
    assert result['status']=='PRICE_READY'
    assert '49,500 VND' in result['draft']
    assert '22/10/2026' in result['draft']
    assert prepare_evidence(result['evidence_pack'])


@pytest.mark.parametrize('symbol', 'VCB BID CTG MBB TCB FPT CMG ELC ITD ICT'.split())
def test_configured_web_router_cannot_send_explicit_price_to_personnel_graph(symbol):
    payload=quote(close='49.5');payload['symbol']=symbol
    payload['source']=payload['bars'][0]['source']='vnstock_js_vci'
    class WrongRouter:
        async def answer(self,*args,**kwargs):
            raise AssertionError('a quote must never reach the personnel graph')
    bridge=MarketResearch(Repository(),services=lambda:(Live(payload),None),now=lambda:NOW)
    engine=LiveResearchService(object(),market=bridge,hybrid_router=WrongRouter())
    result=asyncio.run(engine.answer('giá '+symbol+' hiện tại','test-session',today=NOW.date()))
    assert result['status']=='EVIDENCE_READY'
    assert result['scope']['source_type']=='PRICE'
    assert result['answering']['status']=='DRAFT_READY'
    assert '49,500 VND' in result['answering']['draft']
    assert result['answering']['manifest']['components']['gemini'] is False


@pytest.mark.parametrize('symbol', 'VCB BID CTG MBB TCB FPT CMG ELC ITD ICT'.split())
def test_today_quote_uses_live_feed_even_when_historical_table_is_stale(symbol):
    from src.retrieval_orchestration.price_analytics import PriceAnalytics

    class StaleHistory:
        async def symbols(self): return {symbol}
        async def bars(self, *args):
            raise AssertionError('today quote must not become a historical closing-price query')

    payload = quote(close='49.5'); payload['symbol'] = symbol
    payload['source'] = payload['bars'][0]['source'] = 'vnstock_js_vci'
    bridge = MarketResearch(Repository(), services=lambda: (Live(payload), None), now=lambda: NOW)
    service = LiveResearchService(object(), market=bridge, prices=PriceAnalytics(StaleHistory()))
    result = asyncio.run(service.answer('giá '+symbol+' hôm nay', 'test-session', today=NOW.date()))
    assert result['scope']['source_type'] == 'PRICE'
    assert result['answering']['status'] == 'DRAFT_READY'
    assert '49,500 VND' in result['answering']['draft']


@pytest.mark.parametrize('followup', ['hôm qua', 'ngày 22/10/2026'])
def test_yesterday_after_current_quote_is_a_historical_request(followup):
    from src.retrieval_orchestration.live_research import analyze_live
    first = analyze_live('giá FPT hôm nay', today=NOW.date())
    second = analyze_live(followup, first['scope'], today=NOW.date())
    assert not second['scope']['_market_request'].get('current')
