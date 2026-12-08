"""Cached Entrade 1D daily bar supplement and Vietcap 1D index fallback.

Supplies verified closed daily sessions (e.g. post-dividend or when the database
has not yet run its 15:35 append job or is temporarily unreachable) without
overwriting historical stored rows.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import threading
import time as _time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .universe import BACKGROUND_SYMBOLS

VN = timezone(timedelta(hours=7))
STOCK_ENDPOINT = "https://services.entrade.com.vn/chart-api/v2/ohlcs/stock"
VCI_GAP_ENDPOINT = "https://trading.vietcap.com.vn/api/chart/OHLCChart/gap-chart"
SESSION_FINAL_AT = time(15, 30)
CACHE_TTL_SECONDS = 60.0

VCI_INDEX_MAP = {
    "VNINDEX": "VNINDEX",
    "VN30": "VN30",
    "HNXINDEX": "HNXIndex",
    "UPCOMINDEX": "HNXUpcomIndex",
}

_lock = threading.Lock()
_stock_cache: dict[str, tuple[float, dict]] = {}
_index_cache: dict[str, tuple[float, dict]] = {}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("unexpected redirect from market feed")


def closed_through(now: datetime | None = None) -> date:
    local = (now or datetime.now(VN)).astimezone(VN)
    return local.date() if local.time() >= SESSION_FINAL_AT else local.date() - timedelta(days=1)


def _default_root() -> Path:
    return Path(os.getenv("FINMIND_DATA_ROOT") or Path(__file__).resolve().parents[3])


def _cache_file(root: Path, kind: str, symbol: str) -> Path:
    return root.resolve() / ".agent-state/market-data/entrade-daily" / f"{kind}-{symbol}.json"


def _fmt_price(val: Decimal) -> str:
    quantized = val.quantize(Decimal(".0001"), rounding=ROUND_HALF_UP)
    text = format(quantized.normalize(), "f")
    return "0" if text == "-0" else text


def _dec(val) -> Decimal:
    try:
        out = Decimal(str(val))
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc
    if not out.is_finite() or out <= 0:
        raise ValueError("non-positive price")
    return out


def fetch_entrade_daily_bars(
    symbol: str,
    *,
    days: int = 380,
    now: datetime | None = None,
    root: Path | None = None,
) -> dict | None:
    """Fetch 1D OHLCV bars from Entrade for a 3-letter stock symbol, cached 60s."""
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z]{3}", symbol):
        return None
    current = (now or datetime.now(VN)).astimezone(VN)
    mono = _time.monotonic()
    with _lock:
        hit = _stock_cache.get(symbol)
        if hit is not None and (mono - hit[0]) < CACHE_TTL_SECONDS:
            return dict(hit[1], bars=[dict(b) for b in hit[1]["bars"]])

    base_root = root or _default_root()
    start_ts = int((current - timedelta(days=max(30, min(days, 800)))).timestamp())
    end_ts = int(current.timestamp()) + 300
    url = STOCK_ENDPOINT + "?" + urlencode({
        "symbol": symbol,
        "from": start_ts,
        "to": end_ts,
        "resolution": "1D",
    })
    payload = None
    try:
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "FinMind-Daily-Price/1.0"})
        with build_opener(_NoRedirect()).open(req, timeout=6) as resp:
            raw = resp.read(3 * 1024 * 1024 + 1)
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError("oversized response")
        parsed = json.loads(raw, parse_float=Decimal)
        arrays = [parsed.get(k) for k in ("t", "o", "h", "l", "c", "v")]
        if not all(isinstance(a, list) for a in arrays) or len({len(a) for a in arrays}) != 1 or not arrays[0]:
            raise ValueError("empty series")
        final_day = closed_through(current)
        by_day: dict[date, tuple[int, Decimal, Decimal, Decimal, Decimal, int]] = {}
        for ts, o, h, l, c, v in zip(*arrays, strict=True):
            if type(ts) is not int:
                continue
            day = datetime.fromtimestamp(ts, VN).date()
            if day > current.date():
                continue
            if day not in by_day or ts > by_day[day][0]:
                o_d, h_d, l_d, c_d = _dec(o), _dec(h), _dec(l), _dec(c)
                if not (l_d <= min(o_d, c_d) <= max(o_d, c_d) <= h_d):
                    continue
                vol = int(Decimal(str(v)))
                if vol < 0:
                    continue
                by_day[day] = (ts, o_d, h_d, l_d, c_d, vol)
        if not by_day:
            raise ValueError("no valid daily bars")
        bars = []
        for day, (_, o_d, h_d, l_d, c_d, vol) in sorted(by_day.items()):
            bars.append({
                "date": day.isoformat(),
                "open": _fmt_price(o_d),
                "high": _fmt_price(h_d),
                "low": _fmt_price(l_d),
                "close": _fmt_price(c_d),
                "volume": vol,
                "status": "closed" if day <= final_day else "open",
                "quality": "complete",
                "price_basis": "adjusted",
                "volume_basis": "unknown",
                "price_unit": "thousand_vnd",
                "source": "ENTRADE",
            })
        payload = {
            "symbol": symbol,
            "interval": "1D",
            "source": "ENTRADE",
            "fetched_at": current.isoformat(),
            "price_unit": "thousand_vnd",
            "bars": bars,
        }
        try:
            cache_path = _cache_file(base_root, "stock", symbol)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    except Exception:
        try:
            cache_path = _cache_file(base_root, "stock", symbol)
            if cache_path.is_file():
                saved = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("symbol") == symbol and saved.get("bars"):
                    payload = saved
        except Exception:
            payload = None

    if payload is not None:
        with _lock:
            _stock_cache[symbol] = (_time.monotonic(), payload)
        return dict(payload, bars=[dict(b) for b in payload["bars"]])
    return None


def fetch_index_daily_bars(
    symbol: str,
    *,
    days: int = 300,
    now: datetime | None = None,
    root: Path | None = None,
) -> dict | None:
    """Fallback 1D index bars in points from Vietcap public chart endpoint, cached 60s."""
    vci_sym = VCI_INDEX_MAP.get(symbol)
    if not vci_sym:
        return None
    current = (now or datetime.now(VN)).astimezone(VN)
    mono = _time.monotonic()
    with _lock:
        hit = _index_cache.get(symbol)
        if hit is not None and (mono - hit[0]) < CACHE_TTL_SECONDS:
            return dict(hit[1], bars=[dict(b) for b in hit[1]["bars"]])

    base_root = root or _default_root()
    payload = None
    try:
        body = json.dumps({
            "timeFrame": "ONE_DAY",
            "symbols": [vci_sym],
            "to": int(current.timestamp()) + 300,
            "countBack": max(30, min(days, 400)),
        }).encode("utf-8")
        req = Request(
            VCI_GAP_ENDPOINT,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "FinMind-Daily-Index/1.0",
                "Referer": "https://trading.vietcap.com.vn/",
            },
        )
        with build_opener(_NoRedirect()).open(req, timeout=6) as resp:
            raw = resp.read(3 * 1024 * 1024 + 1)
        arr = json.loads(raw, parse_float=Decimal)
        if not isinstance(arr, list) or not arr or not isinstance(arr[0], dict):
            raise ValueError("invalid index payload")
        item = arr[0]
        arrays = [item.get(k) for k in ("t", "o", "h", "l", "c", "v")]
        if not all(isinstance(a, list) for a in arrays) or len({len(a) for a in arrays}) != 1 or not arrays[0]:
            raise ValueError("empty index series")
        final_day = closed_through(current)
        by_day = {}
        for ts, o, h, l, c, v in zip(*arrays, strict=True):
            stamp = int(Decimal(str(ts)))
            day = datetime.fromtimestamp(stamp, VN).date()
            if day > current.date():
                continue
            o_d, h_d, l_d, c_d = _dec(o), _dec(h), _dec(l), _dec(c)
            if not (l_d <= min(o_d, c_d) <= max(o_d, c_d) <= h_d):
                continue
            vol = max(0, int(Decimal(str(v or 0))))
            by_day[day] = (o_d, h_d, l_d, c_d, vol)
        if not by_day:
            raise ValueError("no valid index bars")
        bars = [
            {
                "date": day.isoformat(),
                "open": _fmt_price(o_d),
                "high": _fmt_price(h_d),
                "low": _fmt_price(l_d),
                "close": _fmt_price(c_d),
                "volume": vol,
                "source": "vnstock_js_vci",
                "status": "closed" if day <= final_day else "pending_reconciliation",
                "quality": "complete",
                "price_basis": "index_points",
                "volume_basis": "unknown",
            }
            for day, (o_d, h_d, l_d, c_d, vol) in sorted(by_day.items())
        ]
        payload = {
            "symbol": symbol,
            "interval": "1D",
            "source": "vnstock_js_vci",
            "fetched_at": current.isoformat(),
            "price_unit": "points",
            "bars": bars,
        }
        try:
            cache_path = _cache_file(base_root, "index", symbol)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    except Exception:
        try:
            cache_path = _cache_file(base_root, "index", symbol)
            if cache_path.is_file():
                saved = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("symbol") == symbol and saved.get("bars"):
                    payload = saved
        except Exception:
            payload = None

    if payload is not None:
        with _lock:
            _index_cache[symbol] = (_time.monotonic(), payload)
        return dict(payload, bars=[dict(b) for b in payload["bars"]])
    return None


def supplement_ohlcv(
    symbol: str,
    payload: dict,
    *,
    limit: int = 250,
    has_db_bars: bool = False,
    now: datetime | None = None,
    root: Path | None = None,
) -> dict:
    """Ensure OHLCV payload includes closed sessions up to closed_through(now)."""
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z]{3}", symbol):
        return payload
    current = (now or datetime.now(VN)).astimezone(VN)
    target_closed = closed_through(current).isoformat()
    existing_bars = payload.get("bars") or []

    if has_db_bars and existing_bars:
        db_dates = [b["date"] for b in existing_bars if b.get("date")]
        last_db_date = max(db_dates) if db_dates else ""
        if last_db_date >= target_closed:
            return payload
        daily = fetch_entrade_daily_bars(symbol, now=current, root=root)
        if not daily or not daily.get("bars"):
            return payload
        by_date = {b["date"]: dict(b) for b in existing_bars if b.get("date")}
        added = False
        for bar in daily["bars"]:
            if bar["date"] > last_db_date:
                existing_today = by_date.get(bar["date"])
                if existing_today and existing_today.get("source", "").startswith("vnstock_"):
                    continue
                by_date[bar["date"]] = dict(bar)
                added = True
        if not added:
            return payload
        ordered = [by_date[d] for d in sorted(by_date)]
        return {
            **payload,
            "source": payload.get("source") or "ENTRADE",
            "price_unit": payload.get("price_unit") or "thousand_vnd",
            "fetched_at": daily["fetched_at"],
            "bars": ordered[-limit:],
        }

    # No DB bars available (e.g. DB offline or symbol not yet loaded): use fresh Entrade 1D series.
    daily = fetch_entrade_daily_bars(symbol, now=current, root=root)
    if not daily or not daily.get("bars"):
        return payload
    by_date = {b["date"]: dict(b) for b in daily["bars"]}
    for bar in existing_bars:
        if bar.get("date") == current.date().isoformat() and str(bar.get("source") or "").startswith("vnstock_"):
            by_date[bar["date"]] = dict(bar)
    ordered = [by_date[d] for d in sorted(by_date)]
    out = {
        **payload,
        "symbol": symbol,
        "interval": "1D",
        "source": payload.get("source") if (payload.get("live") or {}).get("last_success_at") else "ENTRADE",
        "price_unit": "thousand_vnd",
        "fetched_at": (payload.get("live") or {}).get("last_success_at") or daily["fetched_at"],
        "bars": ordered[-limit:],
    }
    return out


def supplement_db_price_rows(
    symbol: str,
    db_rows: list[dict],
    *,
    as_of: date,
    max_rows: int = 260,
    now: datetime | None = None,
    root: Path | None = None,
) -> list[dict]:
    """Append missing closed Entrade 1D rows > max(db_rows.trade_date) up to min(as_of, closed_through)."""
    if not db_rows:
        return db_rows
    current = (now or datetime.now(VN)).astimezone(VN)
    cutoff = min(as_of, closed_through(current))
    last_db_date = max(r["trade_date"] for r in db_rows)
    if last_db_date >= cutoff:
        return db_rows
    daily = fetch_entrade_daily_bars(symbol, days=max(120, max_rows + 90), now=current, root=root)
    if not daily or not daily.get("bars"):
        return db_rows
    template = max(db_rows, key=lambda r: r["trade_date"])
    extra = []
    for bar in daily["bars"]:
        bar_day = date.fromisoformat(bar["date"])
        if last_db_date < bar_day <= cutoff:
            extra.append({
                "price_id": f"entrade-supplement:{symbol}:{bar['date']}",
                "trade_date": bar_day,
                "open": Decimal(bar["open"]),
                "high": Decimal(bar["high"]),
                "low": Decimal(bar["low"]),
                "close": Decimal(bar["close"]),
                "volume": int(bar["volume"]),
                "price_scale": template.get("price_scale", 1000),
                "is_adjusted": template.get("is_adjusted", False),
                "payload_id": template.get("payload_id") or f"entrade-daily:{symbol}",
                "source_id": template.get("source_id"),
                "source_name": template.get("source_name") or "ENTRADE",
                "approval_status": template.get("approval_status") or "APPROVED",
            })
    if not extra:
        return db_rows
    merged = sorted([*db_rows, *extra], key=lambda r: r["trade_date"])
    return merged[-max_rows:]


def fallback_price_analysis(
    symbol: str,
    *,
    as_of: date | None = None,
    now: datetime | None = None,
    root: Path | None = None,
) -> dict | None:
    """Compute price_analysis + trend directly from Entrade/Vietcap 1D when PostgreSQL is offline."""
    from .analysis import analyze_series
    from .trend import analyze_trend

    current = (now or datetime.now(VN)).astimezone(VN)
    today = current.date()
    effective_as_of = today if as_of is None else as_of
    if effective_as_of > today:
        raise ValueError("Ngày phân tích không hợp lệ hoặc ở tương lai.")
    if symbol not in BACKGROUND_SYMBOLS and not re.fullmatch(r"[A-Z]{3}", symbol):
        raise ValueError("Mã cổ phiếu không hợp lệ.")
    daily = fetch_entrade_daily_bars(symbol, days=420, now=current, root=root)
    if not daily or not daily.get("bars"):
        return None
    cutoff = min(effective_as_of, closed_through(current))
    all_rows = []
    for bar in daily["bars"]:
        bar_day = date.fromisoformat(bar["date"])
        if bar_day <= cutoff:
            all_rows.append({
                "price_id": f"entrade-live:{symbol}:{bar['date']}",
                "trade_date": bar_day,
                "open": Decimal(bar["open"]),
                "high": Decimal(bar["high"]),
                "low": Decimal(bar["low"]),
                "close": Decimal(bar["close"]),
                "volume": int(bar["volume"]),
                "price_scale": 1000,
                "is_adjusted": True,
                "payload_id": f"entrade-daily:{symbol}",
                "source_id": "entrade-public-1d",
                "source_name": "ENTRADE",
                "approval_status": "APPROVED",
            })
    if not all_rows:
        return None
    idx_daily = fetch_index_daily_bars("VNINDEX", days=420, now=current, root=root)
    idx_by_day = {}
    if idx_daily and idx_daily.get("bars"):
        for b in idx_daily["bars"]:
            d = date.fromisoformat(b["date"])
            if d <= cutoff:
                idx_by_day[d] = {
                    "index_symbol": "VNINDEX",
                    "trade_date": d,
                    "close": Decimal(b["close"]),
                    "payload_id": "vci-daily:VNINDEX",
                    "source_id": "vci-public-1d",
                    "source_name": "vnstock_js_vci",
                    "approval_status": "APPROVED",
                }
    window_21 = all_rows[-21:]
    bench_21 = [idx_by_day[r["trade_date"]] for r in window_21 if r["trade_date"] in idx_by_day]
    result = analyze_series(
        window_21,
        [],
        bench_21,
        symbol=symbol,
        requested_as_of=effective_as_of,
        today=today,
    )
    try:
        bench_all = [idx_by_day[r["trade_date"]] for r in all_rows[-260:] if r["trade_date"] in idx_by_day]
        result["trend"] = analyze_trend(all_rows[-260:], bench_all, exchange="HOSE", rsi14=None)
    except Exception:
        result["trend"] = None
        result["warnings"].append("trend_unavailable")
    return result
