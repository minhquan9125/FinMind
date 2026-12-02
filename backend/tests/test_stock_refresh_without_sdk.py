from datetime import datetime,date,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
import pytest
import asyncpg
from backend.scripts import refresh_market_prices as refresh

@pytest.mark.asyncio
async def test_daily_stock_refresh_does_not_require_or_call_index_sdk(monkeypatch,tmp_path):
    class Transaction:
        async def __aenter__(self):pass
        async def __aexit__(self,*args):pass
    conn=SimpleNamespace(transaction=lambda **kw:Transaction(),close=AsyncMock())
    monkeypatch.setattr(asyncpg,'connect',AsyncMock(return_value=conn))
    monkeypatch.setattr(refresh,'ROOT',tmp_path)
    monkeypatch.setattr(refresh,'get_settings',lambda:SimpleNamespace(database_url='test'))
    monkeypatch.setattr(refresh,'BatchSDKClient',Mock(side_effect=AssertionError('SDK must not start')))
    row=dict(trade_date=date(2026,11,30),source_name='ENTRADE',source_id='source',price_scale=1000,is_adjusted=False)
    row.update({f:'1' for f in refresh.OHLC})
    monkeypatch.setattr(refresh,'_stored_stocks',AsyncMock(return_value={'FPT':[row]}))
    index=AsyncMock(side_effect=AssertionError('No index read'))
    monkeypatch.setattr(refresh,'_stored_index_series',index)
    monkeypatch.setattr(refresh,'entrade_rows',lambda *args:[])
    monkeypatch.setattr(refresh,'build_receipt',lambda *args:{'comparison':dict(status='compatible',counts={},missing=[],differences=[])})
    seen=[]
    result=await refresh.run(False,include_indexes=False,fetch=lambda url:b'{}',symbols=['FPT'],
        now=datetime(2026,12,2,16,tzinfo=timezone(timedelta(hours=7))),on_report=seen.append)
    assert result==0 and seen[0]['indexes']=={} and seen[0]['indexes_enabled'] is False
    assert set(seen[0]['stocks'])=={'FPT'}
    index.assert_not_awaited()
