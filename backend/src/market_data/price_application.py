"""Choose the saved price source and apply the available live overlay."""

import asyncpg

from .analysis_store import get_stored_bars


class LivePriceDisabled(Exception):
    """The requested index refresh requires a live service."""


class _StoredBars:
    def __init__(self, data):
        self.data = data

    def get_ohlcv(self, symbol, limit):
        return {**self.data, 'bars': self.data['bars'][-limit:]}


async def read_stored_stock_bars(get_pool, symbol):
    try:
        return await get_stored_bars(get_pool(), symbol.upper())
    except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
        return None


def read_stock_chart(symbol, limit, *, stored, repository, live):
    reader = _StoredBars(stored) if stored else repository
    if live is not None:
        return live.read(symbol, limit, repository=reader)
    return reader.get_ohlcv(symbol, limit)


def read_index_chart(symbol, *, cached, repository, live):
    code = symbol.upper()
    if cached:
        if live is not None:
            return live.saved_index_history(code)
        return {**repository.read_index_history(code), 'refresh': {'needed': True, 'stale': True}}
    if live is None:
        raise LivePriceDisabled
    return live.index_history(code)
