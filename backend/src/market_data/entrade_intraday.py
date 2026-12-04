"""Lightweight intraday quote reader using the same public Entrade 1m chart feed."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import re
import time as _time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

VN = timezone(timedelta(hours=7))
ENDPOINT = "https://services.entrade.com.vn/chart-api/v2/ohlcs/stock"
_CACHE_TTL_SECONDS = 30.0
_cache: dict[str, tuple[float, dict]] = {}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("unexpected redirect from intraday market feed")


def _dec(value) -> Decimal:
    try:
        num = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid price value") from exc
    if not num.is_finite() or num <= 0:
        raise ValueError("non-positive price value")
    return num


def _fetch_sync(symbol: str, today: date, now: datetime) -> dict | None:
    if not re.fullmatch(r"[A-Z]{3}", symbol):
        return None
    start_ts = int(datetime.combine(today, time(0, 0), VN).timestamp())
    end_ts = int(now.timestamp()) + 300
    url = ENDPOINT + "?" + urlencode({
        "symbol": symbol,
        "from": start_ts,
        "to": end_ts,
        "resolution": "1",
    })
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "FinMind-Intraday-Quote/1.0"})
    with build_opener(_NoRedirect()).open(req, timeout=5) as resp:
        raw = resp.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        return None
    data = json.loads(raw)
    stamps = data.get("t") or []
    opens = data.get("o") or []
    highs = data.get("h") or []
    lows = data.get("l") or []
    closes = data.get("c") or []
    vols = data.get("v") or []
    if not (stamps and len(stamps) == len(opens) == len(highs) == len(lows) == len(closes) == len(vols)):
        return None

    today_bars = []
    for ts, o, h, l, c, v in zip(stamps, opens, highs, lows, closes, vols):
        dt = datetime.fromtimestamp(ts, VN)
        if dt.date() != today:
            continue
        today_bars.append((dt, _dec(o), _dec(h), _dec(l), _dec(c), int(v)))
    if not today_bars:
        return None

    today_bars.sort(key=lambda item: item[0])
    last_dt = today_bars[-1][0]
    return {
        "symbol": symbol,
        "date": today,
        "observed_at": last_dt,
        "open": today_bars[0][1],
        "high": max(b[2] for b in today_bars),
        "low": min(b[3] for b in today_bars),
        "close": today_bars[-1][4],
        "volume": sum(b[5] for b in today_bars),
        "bar_count": len(today_bars),
        "source": "ENTRADE",
    }


async def get_entrade_intraday_quote(symbol: str, *, today: date | None = None) -> dict | None:
    """Fetch today's aggregated 1-minute intraday OHLCV from Entrade, cached for 30s."""
    now = datetime.now(VN)
    target_day = today or now.date()
    if target_day != now.date():
        return None
    key = f"{symbol}:{target_day.isoformat()}"
    cached = _cache.get(key)
    if cached is not None and (_time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return dict(cached[1])
    try:
        quote = await asyncio.to_thread(_fetch_sync, symbol, target_day, now)
    except Exception:
        return None
    if quote is not None:
        _cache[key] = (_time.monotonic(), dict(quote))
    return quote
