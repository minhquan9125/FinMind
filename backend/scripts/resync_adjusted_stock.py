"""Resync one stock's full ENTRADE price history after a dividend/split adjustment.

Default mode is dry-run (read-only). Pass --apply with a DB owner/admin URL
(having UPDATE/INSERT privileges on public.price_bars and public.price_indicators)
to back up existing rows to JSON and atomically update history, append missing
closed sessions, and recompute SMA20/SMA50/RSI14 in one transaction.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, time
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.scripts import ingest_market_news_to_supabase as ingest
from backend.scripts.refresh_market_prices import (
    ENDPOINT,
    OHLC,
    VN,
    _fetch_entrade,
    _indicators,
    closed_through,
    entrade_rows,
)
from backend.src.core.config import get_settings


def _normalize_symbol(symbol: str) -> str:
    sym = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", sym):
        raise ValueError(f"Invalid 3-letter ticker: {symbol!r}")
    return sym


async def resync_stock(
    symbol: str,
    *,
    apply: bool = False,
    database_url: str | None = None,
    now: datetime | None = None,
    fetch=_fetch_entrade,
    backup_dir: Path | None = None,
) -> dict:
    import asyncpg

    symbol = _normalize_symbol(symbol)
    now = now or datetime.now(VN)
    through = closed_through(now)
    dsn = (
        database_url
        or os.environ.get("RESYNC_DATABASE_URL")
        or os.environ.get("ADMIN_INGEST_DATABASE_URL")
        or get_settings().database_url
    )
    folder = (backup_dir or (ROOT / "outputs" / "market-resync")) / f"{symbol}-{now:%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True, exist_ok=True)

    conn = await asyncpg.connect(dsn, timeout=10, command_timeout=120, statement_cache_size=0)
    try:
        company_id = await conn.fetchval("SELECT company_id FROM public.companies WHERE symbol = $1", symbol)
        if company_id is None:
            raise ValueError(f"{symbol}: company not found in public.companies")

        frozen_refs = await conn.fetchval(
            """SELECT count(*) FROM public.corpus_prices cp
               JOIN public.price_bars pb USING (price_id)
               WHERE pb.company_id = $1""",
            company_id,
        )
        if frozen_refs:
            raise RuntimeError(f"{symbol}: refused because {frozen_refs} frozen corpus_prices rows reference price_bars")

        stored = await conn.fetch(
            """SELECT price_id, trade_date, open, high, low, close, volume, price_scale, is_adjusted, payload_id
               FROM public.price_bars
               WHERE company_id = $1
               ORDER BY trade_date""",
            company_id,
        )
        if not stored:
            raise ValueError(f"{symbol}: no existing price_bars found")

        min_date = stored[0]["trade_date"]
        basis = {"source_name": "ENTRADE", "price_scale": int(stored[-1]["price_scale"]), "is_adjusted": bool(stored[-1]["is_adjusted"])}
        url = ENDPOINT + "?" + urlencode({
            "symbol": symbol,
            "from": int(datetime.combine(min_date, time(), VN).timestamp()),
            "to": int(now.timestamp()),
            "resolution": "1D",
        })
        raw = await asyncio.to_thread(fetch, url)
        raw_path = folder / f"{symbol}-entrade-full.json"
        raw_path.write_bytes(raw)

        rows = entrade_rows(symbol, raw, basis, {r["trade_date"] for r in stored}, min_date, through, url)
        by_date = {date.fromisoformat(r["trade_date"]): r for r in rows}

        existing_by_date = {r["trade_date"]: r for r in stored}
        missing_in_source = sorted(set(existing_by_date) - set(by_date))
        to_update = []
        unchanged = 0
        for d, old in sorted(existing_by_date.items()):
            cand = by_date.get(d)
            if cand is None:
                continue
            same = (
                all(Decimal(str(old[f])) == Decimal(str(cand[f])) for f in OHLC)
                and int(old["volume"]) == int(cand["volume"])
            )
            if same:
                unchanged += 1
            else:
                to_update.append((old["price_id"], d, cand))

        to_insert = [(d, by_date[d]) for d in sorted(set(by_date) - set(existing_by_date))]

        summary = {
            "symbol": symbol,
            "apply": apply,
            "closed_through": through.isoformat(),
            "stored_before": len(stored),
            "source_rows": len(rows),
            "to_update": len(to_update),
            "unchanged": unchanged,
            "to_insert": len(to_insert),
            "new_dates": [d.isoformat() for d, _ in to_insert],
            "missing_in_source": [d.isoformat() for d in missing_in_source],
            "committed": False,
            "backup_dir": str(folder),
        }

        backup_path = folder / f"{symbol}-backup-existing.json"
        backup_path.write_text(
            json.dumps(
                [
                    {
                        "price_id": str(r["price_id"]),
                        "trade_date": r["trade_date"].isoformat(),
                        **{f: str(r[f]) for f in OHLC},
                        "volume": int(r["volume"]),
                        "payload_id": str(r["payload_id"]) if r["payload_id"] else None,
                    }
                    for r in stored
                ],
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

        if apply and (to_update or to_insert):
            async with conn.transaction():
                await conn.execute("SET LOCAL lock_timeout = '5s'")
                await conn.execute("LOCK TABLE public.price_bars, public.price_indicators IN SHARE ROW EXCLUSIVE MODE")
                payload_id = await ingest.store_payload(
                    conn,
                    raw_path,
                    "ENTRADE",
                    "MARKET_DATA",
                    f"{symbol} full post-adjustment ENTRADE history resync through {through.isoformat()}",
                    json.loads(raw),
                    len(rows),
                    immutable=True,
                )
                if to_update:
                    await conn.executemany(
                        """UPDATE public.price_bars
                           SET open = $2::numeric, high = $3::numeric, low = $4::numeric,
                               close = $5::numeric, volume = $6, payload_id = $7
                           WHERE price_id = $1""",
                        [
                            (
                                price_id,
                                cand["open"],
                                cand["high"],
                                cand["low"],
                                cand["close"],
                                int(cand["volume"]),
                                payload_id,
                            )
                            for price_id, _, cand in to_update
                        ],
                    )
                if to_insert:
                    await conn.executemany(
                        """INSERT INTO public.price_bars
                               (company_id, payload_id, trade_date, is_adjusted, price_scale, open, high, low, close, volume)
                           VALUES ($1, $2, $3, $4, $5, $6::numeric, $7::numeric, $8::numeric, $9::numeric, $10)""",
                        [
                            (
                                company_id,
                                payload_id,
                                d,
                                basis["is_adjusted"],
                                basis["price_scale"],
                                cand["open"],
                                cand["high"],
                                cand["low"],
                                cand["close"],
                                int(cand["volume"]),
                            )
                            for d, cand in to_insert
                        ],
                    )

                closes = await conn.fetch(
                    """SELECT price_id, trade_date, close FROM public.price_bars
                       WHERE company_id = $1 ORDER BY trade_date""",
                    company_id,
                )
                stats = _indicators([{"trade_date": r["trade_date"].isoformat(), "close": str(r["close"])} for r in closes])
                existing_pi = {
                    r["price_id"]
                    for r in await conn.fetch(
                        """SELECT pi.price_id FROM public.price_indicators pi
                           JOIN public.price_bars pb USING (price_id)
                           WHERE pb.company_id = $1""",
                        company_id,
                    )
                }
                pi_updates = []
                pi_inserts = []
                for r, s in zip(closes, stats, strict=True):
                    if s["sma20"] is None and s["sma50"] is None and s["rsi14"] is None:
                        continue
                    row_tuple = (r["price_id"], s["sma20"], s["sma50"], s["rsi14"])
                    if r["price_id"] in existing_pi:
                        pi_updates.append(row_tuple)
                    else:
                        pi_inserts.append(row_tuple)
                if pi_updates:
                    await conn.executemany(
                        """UPDATE public.price_indicators
                           SET sma20 = $2::numeric, sma50 = $3::numeric, rsi14 = $4::numeric, updated_at = now()
                           WHERE price_id = $1""",
                        pi_updates,
                    )
                if pi_inserts:
                    await conn.executemany(
                        """INSERT INTO public.price_indicators (price_id, sma20, sma50, rsi14)
                           VALUES ($1, $2::numeric, $3::numeric, $4::numeric)""",
                        pi_inserts,
                    )
                summary["indicators_updated"] = len(pi_updates)
                summary["indicators_inserted"] = len(pi_inserts)
                summary["committed"] = True

        (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return summary
    finally:
        await conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True, help="3-letter stock symbol, e.g. FPT")
    parser.add_argument("--apply", action="store_true", help="write updates to DB (default: dry-run)")
    parser.add_argument("--database-url", default=None, help="PostgreSQL DSN with UPDATE/INSERT on price_bars/price_indicators")
    args = parser.parse_args(argv)
    result = asyncio.run(resync_stock(args.symbol, apply=args.apply, database_url=args.database_url))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
