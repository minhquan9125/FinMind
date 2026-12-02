"""Use cases for company health, screening and year-over-year comparison."""
import asyncio

from .health_repository import (
    _CACHE, _health_rows, _merge, _resolve_quarter_basis, _source_page,
    citation_for, fetch_health_records,
)


def _latest_health(rows, symbol):
    from .health import _period, analyze_company
    periods = sorted({row['period'] for row in rows if row['symbol'] == symbol},
                     key=lambda p: (_period(p)[0], _period(p)[1] or 5), reverse=True)
    latest = None
    for period in periods:
        candidate = analyze_company(rows, symbol=symbol, period=period)
        latest = latest or candidate
        if candidate['status'] != 'insufficient_data':
            return candidate
    return latest


async def get_screening_health(pool, symbols) -> dict:
    """Read verified health inputs once for the market-wide comparison."""
    from .health_passage import compact_health
    async with asyncio.timeout(12):
        async with pool.acquire() as conn, conn.transaction(readonly=True):
            rows = await _health_rows(conn)
    results = {}
    for symbol in symbols:
        try:
            target = _latest_health(rows, symbol)
        except ValueError:
            continue
        if target is not None:
            results[symbol] = compact_health(target, {}, [])
    return results


def _yoy(target) -> dict:
    from .health import instant_change
    period = target['period']
    prior = f'{int(period[:4]) - 1}{period[4:]}'
    facts = {(row['period'], row['metric']): row for row in target['evidence']}
    metrics = {}
    for name in ('revenue', 'profit', 'assets', 'liabilities', 'equity'):
        now, before = facts.get((period, name)), facts.get((prior, name))
        values = [row['value'] if row and row.get('unit') == 'VND' else None for row in (now, before)]
        change = (target['metric_inputs'][name]['comparison']['value'] if name in ('revenue', 'profit')
                  else instant_change(now, before))
        metrics[name] = dict(current=values[0], prior=values[1], change_percent=change,
                             title=(now or {}).get('source_document_title'), page=(now or {}).get('source_page'))
    return dict(symbol=target['symbol'], industry=target['industry'], period=period, metrics=metrics)


async def get_yoy_comparison(pool, symbol: str, metrics=None) -> dict | None:
    """The newest period that can be compared with the same period last year for the asked metrics.

    `newest` is the latest reported period, so the reader can say when it had to step back. A percentage is given
    only when both rows share one proven basis."""
    from .health import _period, analyze_company
    async with asyncio.timeout(12):
        async with pool.acquire() as conn, conn.transaction(readonly=True):
            rows = await _health_rows(conn)
    periods = sorted({row['period'] for row in rows if row['symbol'] == symbol},
                     key=lambda p: (_period(p)[0], _period(p)[1] or 5), reverse=True)
    newest = None
    for period in periods[:8]:
        candidate = {**_yoy(analyze_company(rows, symbol=symbol, period=period)), 'newest': periods[0]}
        newest = newest or candidate
        if any(candidate['metrics'][m]['change_percent'] is not None for m in metrics or candidate['metrics']):
            return candidate
    return newest


async def get_financial_health(pool, symbol: str) -> dict | None:
    """Compact health for chat (see health_passage.compact_health) or None when the symbol has no BCTC.
    Read-only; picks the latest period with at least one verified signal, else the latest period."""
    from .health import analyze_company
    from .health_passage import compact_health
    from .peers import compare_peers
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            rows = await _health_rows(conn)
            target = _latest_health(rows, symbol)
            if target is None:
                return None
            analyses = []
            for other in sorted({r['symbol'] for r in rows if r['period'] == target['period']}):
                try:
                    analyses.append(target if other == symbol else
                                    analyze_company(rows, symbol=other, period=target['period']))
                except ValueError:  # an ambiguous peer is left out of the comparison, not fatal
                    continue
            try:
                peers = compare_peers(analyses, symbol=symbol)
            except ValueError:
                peers = {}
            citations = []
            for row in target['evidence']:
                if row.get('observation_id') and row.get('period') == target['period']:
                    cite = await citation_for(conn, row['observation_id'])
                    if cite and cite not in citations:
                        citations.append(cite)
    health = compact_health(target, peers, citations)
    period = health['period']
    health['period'] = period if '-Q' in period else f'{period}-YEAR'
    return health
