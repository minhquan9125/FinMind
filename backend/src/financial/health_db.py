"""Read BCTC observations from the DB for the health calculator, merged with the current verification."""
import asyncio
from decimal import Decimal
import json
import re
from uuid import UUID

_PERIOD_BASIS = {'ANNUAL': 'YEAR', 'STANDALONE_QUARTER': 'QUARTER', 'YEAR_TO_DATE': 'YTD'}

_SQL = """
WITH latest AS (
  SELECT r.*, max(r.report_version) OVER (PARTITION BY r.company_id, r.period_id, r.statement_scope) AS top_version
  FROM financial_reports r JOIN companies c ON c.company_id = r.company_id WHERE c.symbol = ANY($1::text[])
)
SELECT c.symbol, c.industry_type, m.section, m.code, p.period_code, o.value, o.unit, o.scale, o.currency,
       o.locator_json::text AS locator_text, l.published_at, o.observation_id, l.payload_id,
       s.name AS source_name, rp.source_uri, rp.sha256, s.approval_status, l.report_id, l.report_version,
       l.restated_from_id, v.status AS v_status, v.unit AS v_unit, v.unit_status, v.statement_scope AS v_scope,
       v.period_basis, v.period_start, v.period_end, v.fiscal_year_end, v.fiscal_label_convention,
       v.comparison_basis, v.checks::text AS v_checks, v.evidence::text AS v_evidence,
       d.title AS source_document_title, d.source_url AS source_document_url
FROM latest l
JOIN companies c ON c.company_id = l.company_id
JOIN reporting_periods p ON p.period_id = l.period_id
JOIN observations o ON o.report_id = l.report_id
JOIN metrics m ON m.metric_id = o.metric_id
LEFT JOIN raw_payloads rp ON rp.payload_id = l.payload_id
LEFT JOIN ingestion_jobs j ON j.job_id = l.job_id
LEFT JOIN sources s ON s.source_id = j.source_id
LEFT JOIN LATERAL (SELECT * FROM financial_report_verifications v WHERE v.report_id = l.report_id
                   ORDER BY v.verified_at DESC, v.verification_id DESC LIMIT 1) v ON true
LEFT JOIN documents d ON d.document_id = v.document_id
WHERE l.report_version = l.top_version AND ($2::text[] IS NULL OR m.code = ANY($2::text[]))
ORDER BY c.symbol, p.period_code, m.code
"""


def _loads(text):
    return json.loads(text, parse_float=Decimal, parse_int=Decimal)


def _source_page(evidence, code):
    if isinstance(evidence, str):
        evidence = _loads(evidence)
    for item in evidence or []:
        if isinstance(item, dict) and item.get('metric') == code:
            page = item.get('page')
            if isinstance(page, (int, Decimal)) and not isinstance(page, bool) and page > 0 and page == int(page):
                return int(page)
    return None


def _payload_value(payload, locator, period_code):
    """Exact Decimal from the raw payload, or None when the shape or row is not found."""
    rows = payload.get(locator.get('source_section')) if isinstance(payload, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if (isinstance(row, dict) and row.get('period_label') == period_code
                and row.get('ratioType') == locator.get('ratio_type')):
            value = row.get(locator.get('source_field'))
            return value if isinstance(value, Decimal) else None
    return None


def _merge(row, locator):
    """Copy each verification field into the locator only when its own check passed."""
    if row['section'] == 'CASH_FLOW':
        for key in ('unit_status', 'statement_scope', 'period_basis', 'comparison_basis',
                    'reported_comparison_basis', 'fiscal_label_convention', 'fiscal_year_end',
                    'period_start', 'period_end'):
            locator.pop(key, None)
    if row['v_status'] is None or row['v_status'] == 'MISMATCH':
        return
    checks = (_loads(row['v_checks']) if isinstance(row['v_checks'], str) else row['v_checks']) or {}
    metric_comparison = (checks.get('comparison') or {}).get(row['code'], row['comparison_basis'])
    if metric_comparison == 'RESTATED':
        locator['reported_comparison_basis'] = 'RESTATED'
    if row['section'] == 'CASH_FLOW':
        evidence = (_loads(row['v_evidence']) if isinstance(row['v_evidence'], str) else row['v_evidence']) or []
        own = checks.get(row['code']) or {}
        if (own.get('result') != 'FOUND' or not own.get('unit_matches_page')
                or not any(e.get('metric') == row['code'] and e.get('page') for e in evidence
                           if isinstance(e, dict))):
            return
        basis = (checks.get('period_basis_by_section') or {}).get('CASH_FLOW')
        if row['unit_status'] == 'VERIFIED':
            locator['unit_status'] = 'VERIFIED'
        if row['v_scope'] not in (None, 'UNKNOWN'):
            locator['statement_scope'] = row['v_scope']
        if basis in _PERIOD_BASIS:
            locator['period_basis'] = _PERIOD_BASIS[basis]
        if metric_comparison == 'AS_REPORTED':
            locator['comparison_basis'] = metric_comparison
        if row['fiscal_label_convention'] not in (None, 'UNKNOWN'):
            locator['fiscal_label_convention'] = row['fiscal_label_convention']
            if row['fiscal_year_end']:
                locator['fiscal_year_end'] = row['fiscal_year_end']
        for key in ('period_start', 'period_end'):
            if row[key] is not None:
                locator[key] = row[key].isoformat()
        return
    # the unit check covers money only, never ratio units
    if row['unit_status'] == 'VERIFIED' and row['section'] != 'RATIO':
        locator['unit_status'] = 'VERIFIED'
    if row['v_scope'] not in (None, 'UNKNOWN'):
        locator['statement_scope'] = row['v_scope']
    if row['section'] == 'BALANCE_SHEET':
        locator['period_basis'] = 'INSTANT'
    elif row['period_basis'] in _PERIOD_BASIS:
        locator['period_basis'] = _PERIOD_BASIS[row['period_basis']]
    # A restated prior period is not comparable: leave the basis unknown so the pair is never compared.
    if metric_comparison not in (None, 'UNKNOWN', 'RESTATED'):
        locator['comparison_basis'] = metric_comparison
    if row['fiscal_label_convention'] not in (None, 'UNKNOWN'):
        locator['fiscal_label_convention'] = row['fiscal_label_convention']
        if row['fiscal_year_end']:
            locator['fiscal_year_end'] = row['fiscal_year_end']
    for key in ('period_start', 'period_end'):
        if row[key] is not None:
            locator[key] = row[key].isoformat()
    if row['section'] == 'BALANCE_SHEET' and row['period_end'] is not None:
        locator['period_start'] = locator['period_end']  # a balance sheet is a single day (INSTANT)


def _printed_numbers(evidence, code):
    """Whole numbers of the metric's verified PDF row, in printed order."""
    evidence = _loads(evidence) if isinstance(evidence, str) else evidence or []
    snippet = next((e.get('snippet') or '' for e in evidence if isinstance(e, dict) and e.get('metric') == code
                    and e.get('page')), '')
    return [Decimal(n.replace('.', '')) for n in re.findall(r'\d{1,3}(?:\.\d{3}){2,}', snippet)]


def _resolve_quarter_basis(rows, records):
    """The four-quarter check cannot run before the year ends. A report that prints this quarter's value right
    beside the same quarter of last year, already proven to be a standalone quarter, proves the same basis."""
    known = {(r['symbol'], r['section'], r['code'], r['period_code']): r for r in records}
    for row, record in zip(rows, records):
        locator, period = record['locator_json'], record['period_code']
        if (record['section'] != 'INCOME_STATEMENT' or '-Q' not in period or locator.get('period_basis') in
                _PERIOD_BASIS.values() or row['v_status'] in (None, 'MISMATCH')):
            continue
        prior = known.get((record['symbol'], record['section'], record['code'], f'{int(period[:4]) - 1}{period[4:]}'))
        if prior is None or prior['locator_json'].get('period_basis') != 'QUARTER':
            continue
        values = [r['value'] * (r['scale'] or 1) if r['value'] is not None else None for r in (record, prior)]
        printed = _printed_numbers(row['v_evidence'], record['code'])
        if None not in values and values in [printed[i:i + 2] for i in range(len(printed) - 1)]:
            locator['period_basis'] = 'QUARTER'


async def fetch_health_records(conn, symbols: list[str], *, metric_codes: list[str] | None = None) -> list[dict]:
    rows = await conn.fetch(_SQL, list(symbols), metric_codes)
    payload_ids = list({row['payload_id'] for row in rows if row['payload_id']})
    payloads = {}
    if payload_ids:
        payload_rows = await conn.fetch(
            'SELECT payload_id, payload::text AS payload FROM raw_payloads WHERE payload_id=ANY($1::uuid[])',
            payload_ids)
        payloads = {row['payload_id']: _loads(row['payload']) for row in payload_rows if row['payload']}
    records = []
    for row in rows:
        locator = _loads(row['locator_text']) if row['locator_text'] else {}
        pid = row['payload_id']
        value = _payload_value(payloads.get(pid), locator, row['period_code'])
        _merge(row, locator)
        source_page = _source_page(row['v_evidence'], row['code']) if row['v_status'] != 'MISMATCH' else None
        unit, currency = row['unit'], row['currency']
        if locator.get('unit_status') == 'VERIFIED' and row['section'] != 'RATIO' and row['unit'] != 'VND_PER_SHARE':
            unit = row['v_unit'] or 'VND'
            currency = 'VND'  # imports leave currency NULL; the verified unit is Vietnamese dong
        records.append(dict(
            symbol=row['symbol'], industry_type=row['industry_type'], section=row['section'], code=row['code'],
            period_code=row['period_code'], value=row['value'] if value is None else value, unit=unit,
            scale=row['scale'], currency=currency, locator_json=locator, published_at=row['published_at'],
            # ids as text: the calculator's provenance check requires strings, and asyncpg returns UUID objects
            observation_id=_id(row['observation_id']), payload_id=_id(pid), source_name=row['source_name'],
            source_uri=row['source_uri'], sha256=row['sha256'], approval_status=row['approval_status'],
            source_document_title=row['source_document_title'] if source_page is not None else None,
            source_document_url=row['source_document_url'] if source_page is not None else None,
            source_page=source_page,
            report_id=_id(row['report_id']), report_version=row['report_version'],
            restated_from_id=_id(row['restated_from_id'])))
    _resolve_quarter_basis(rows, records)
    return records


def _id(value):
    return None if value is None else str(value)


async def citation_for(conn, observation_id) -> dict | None:
    observation_id = UUID(str(observation_id))
    row = await conn.fetchrow(
        'SELECT m.code, v.status, v.evidence, d.title, d.source_url FROM observations o '
        'JOIN metrics m ON m.metric_id=o.metric_id '
        'JOIN LATERAL (SELECT * FROM financial_report_verifications v WHERE v.report_id=o.report_id '
        'ORDER BY v.verified_at DESC, v.verification_id DESC LIMIT 1) v ON true '
        'JOIN documents d ON d.document_id=v.document_id WHERE o.observation_id=$1', observation_id)
    if row is None or row['status'] == 'MISMATCH':
        return None
    evidence = row['evidence']
    evidence = json.loads(evidence) if isinstance(evidence, str) else evidence or []
    page = next((e.get('page') for e in evidence if isinstance(e, dict) and e.get('metric') == row['code']), None)
    if page is None:  # no page means this number was not found in the PDF: do not cite it
        return None
    return dict(title=row['title'], url=row['source_url'], page=page)


# ---- chat evidence (MARKET_ANALYSIS): verified BCTC health for one symbol, with citation links ----
CACHE_SECONDS = 600  # rows for every symbol are re-read at most every 10 minutes, not on each chat question
_CACHE: dict = {'at': None, 'rows': None}


async def _health_rows(conn) -> list[dict]:
    import time
    from .health_store import MAP, REVENUE_CODES, canonical_rows
    now = time.monotonic()
    if _CACHE['rows'] is None or now - _CACHE['at'] > CACHE_SECONDS:
        symbols = [r['symbol'] for r in await conn.fetch(
            'SELECT DISTINCT c.symbol FROM companies c JOIN financial_reports r USING (company_id) ORDER BY 1')]
        metrics = sorted(set(REVENUE_CODES.values()).union(*MAP.values()))
        _CACHE.update(rows=canonical_rows(await fetch_health_records(conn, symbols, metric_codes=metrics)), at=now)
    return _CACHE['rows']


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
