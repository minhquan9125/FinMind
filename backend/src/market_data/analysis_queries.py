"""Use cases that combine stored market inputs and calculators."""
from datetime import date, datetime
import re

from .activity import VN
from .analysis import analyze_series
from .analysis_store import get_stored_bars, read_analysis_inputs, read_trend_inputs
from .trend import BENCHMARK, MAX_SESSIONS, analyze_trend

SESSIONS = 21


async def get_price_trend(pool, symbol, as_of=None) -> dict:
    """Trend labels from up to 260 stored sessions <= as_of, read in one read-only transaction.
    ValueError: bad request or inconsistent data. LookupError: no stored prices."""
    today = datetime.now(VN).date()
    as_of = today if as_of is None else as_of
    if type(symbol) is not str or not re.fullmatch("[A-Z]{3}", symbol):
        raise ValueError("Mã cổ phiếu không hợp lệ.")
    if type(as_of) is not date or as_of > today:
        raise ValueError("Ngày phân tích không hợp lệ hoặc ở tương lai.")
    prices, index, exchange, rsi14 = await read_trend_inputs(pool, symbol, as_of, MAX_SESSIONS, BENCHMARK)
    return analyze_trend([dict(row) for row in prices], [dict(row) for row in index], exchange=exchange, rsi14=rsi14)


async def get_price_analysis(pool, symbol, as_of=None) -> dict:
    """ValueError: bad request. LookupError: no stored data. RuntimeError: stored data unusable."""
    today = datetime.now(VN).date()
    as_of = today if as_of is None else as_of
    if type(symbol) is not str or not re.fullmatch("[A-Z]{3}", symbol):
        raise ValueError("Mã cổ phiếu không hợp lệ.")
    if type(as_of) is not date or as_of > today:
        raise ValueError("Ngày phân tích không hợp lệ hoặc ở tương lai.")
    prices, activity, benchmark, stored = await read_analysis_inputs(pool, symbol, as_of, SESSIONS)
    try:
        result = analyze_series([dict(row) for row in prices], [dict(row) for row in activity],
                                [dict(row) for row in benchmark],
                                symbol=symbol, requested_as_of=as_of, today=today)
    except ValueError as exc:
        raise RuntimeError("Stored price series is inconsistent") from exc
    if not stored:
        result["warnings"].append("activity_storage_unavailable")
    return result
