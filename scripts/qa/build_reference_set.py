"""Freeze reproducible QA reference answers from repository source snapshots.

These answers describe the stored snapshot. They do not certify the financial
truth of a provider, or replace the independent human audit required by SRS.
"""
import hashlib
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'docs/qa/datasets/snapshot-v1'
SYMBOLS = ('VCB', 'BID', 'CTG', 'MBB', 'TCB', 'FPT', 'CMG', 'ELC', 'ITD', 'ICT')
LABELS = {
    'NET_REVENUE': 'doanh thu thuần', 'TOTAL_OPERATING_INCOME': 'tổng thu nhập hoạt động',
    'PROFIT_AFTER_TAX': 'lợi nhuận sau thuế', 'TOTAL_ASSETS': 'tổng tài sản',
    'OWNERS_EQUITY': 'vốn chủ sở hữu',
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build_extended_reference(sources):
    """Build source-pinned initial S1, News/Event, and Refusal/Challenge references."""
    records = []

    # 1. Sprint 1 initial reference Q&A (2025-YEAR, disjoint from calibration 2023-YEAR and final 2024-YEAR/Q1)
    for symbol in ('FPT', 'VCB', 'BID'):
        source = ROOT / 'data/normalized' / f'{symbol}.json'
        raw = source.read_bytes()
        data = json.loads(raw.decode('utf-8-sig'), parse_float=Decimal)
        source_path = source.relative_to(ROOT).as_posix()
        bank = data['industry'] == 'BANK'
        raw_key = 'isb38' if bank else 'isa3'
        metric = 'TOTAL_OPERATING_INCOME' if bank else 'NET_REVENUE'
        rows = data['financial_data']['income_statement']
        matches = [(idx, row) for idx, row in enumerate(rows) if row['period_label'] == '2025-YEAR']
        if len(matches) != 1:
            raise ValueError(f'{symbol}/income_statement/2025-YEAR: expected one source row')
        idx, row = matches[0]
        value = row[raw_key]
        if value is None or not Decimal(str(value)).is_finite():
            raise ValueError(f'{symbol}/{metric}/2025-YEAR: no finite value')
        records.append({
            'id': f'EXT-S1-{len(records) + 1:03d}',
            'question': f'{LABELS[metric].capitalize()} {symbol} năm 2025 là bao nhiêu theo snapshot?',
            'category': 'initial_s1_reference',
            'company': symbol,
            'period': '2025-YEAR',
            'metric_code': metric,
            'expected_value': str(value),
            'unit': 'SOURCE_NATIVE',
            'statement_scope': 'UNKNOWN',
            'source_path': source_path,
            'source_sha256': digest(raw),
            'locator': {'kind': 'json_pointer', 'pointer': f'/financial_data/income_statement/{idx}/{raw_key}'},
        })

    # 2. News / Event reference Q&A pinned to data/News/<TICKER>/events.json
    for symbol in ('FPT', 'VCB', 'CTG', 'MBB', 'TCB'):
        news_path = ROOT / 'data/News' / symbol / 'events.json'
        raw = news_path.read_bytes()
        events = json.loads(raw.decode('utf-8'))
        source_path = news_path.relative_to(ROOT).as_posix()
        sources[source_path] = {'sha256': digest(raw), 'provider': 'FINMIND_NEWS_EXTRACTION'}
        for idx, evt in enumerate(events[:2]):
            sup = (evt.get('supporting_sources') or [{}])[0]
            url = sup.get('url', '')
            pub_date = sup.get('publish_date', '')
            if not url:
                continue
            records.append({
                'id': f'EXT-NEWS-{symbol}-{idx + 1:02d}',
                'question': f'Sự kiện {evt["event_type"]} ({evt["event_id"]}) của {symbol} lấy từ nguồn nào?',
                'category': 'news_event_provenance',
                'company': symbol,
                'event_id': evt['event_id'],
                'expected_url': url,
                'publish_date': pub_date,
                'source_path': source_path,
                'source_sha256': digest(raw),
                'locator': {'kind': 'json_pointer', 'pointer': f'/{idx}/supporting_sources/0/url'},
            })

    # 3. Challenge / Refusal / Clarification reference Q&A pinned to data/router/v3/router_challenge_set.json
    challenge_path = ROOT / 'data/router/v3/router_challenge_set.json'
    ch_raw = challenge_path.read_bytes()
    ch_data = json.loads(ch_raw.decode('utf-8'))
    ch_rel = challenge_path.relative_to(ROOT).as_posix()
    sources[ch_rel] = {'sha256': digest(ch_raw), 'dataset_version': ch_data.get('dataset_version', 'v3')}
    for idx, case in enumerate(ch_data.get('cases', [])[:10]):
        records.append({
            'id': f'EXT-CHAL-{case["id"]}',
            'question': case['question'],
            'category': 'router_challenge_refusal',
            'expected_decision': case.get('expected_decision'),
            'expected_route': case.get('expected_route'),
            'source_path': ch_rel,
            'source_sha256': digest(ch_raw),
            'locator': {'kind': 'json_pointer', 'pointer': f'/cases/{idx}/expected_decision'},
        })

    return records


def build():
    groups = {'calibration': [], 'final': []}
    sources = {}
    for symbol in SYMBOLS:
        source = ROOT / 'data/normalized' / (symbol + '.json')
        raw = source.read_bytes()
        data = json.loads(raw.decode('utf-8-sig'), parse_float=Decimal)
        source_path = source.relative_to(ROOT).as_posix()
        sources[source_path] = {'sha256': digest(raw), 'dataset_version': data['dataset_version'],
                                'provider': data['sources']['fundamentals']}
        bank = data['industry'] == 'BANK'
        fields = [('income_statement', 'isb38' if bank else 'isa3',
                   'TOTAL_OPERATING_INCOME' if bank else 'NET_REVENUE'),
                  ('income_statement', 'isa20', 'PROFIT_AFTER_TAX'),
                  ('balance_sheet', 'bsa53', 'TOTAL_ASSETS'),
                  ('balance_sheet', 'bsa78', 'OWNERS_EQUITY')]
        for split, period in [('calibration', '2023-YEAR'), ('final', '2024-YEAR'), ('final', '2024-Q1')]:
            for section, raw_key, metric in fields:
                rows = data['financial_data'][section]
                matches = [(index, row) for index, row in enumerate(rows) if row['period_label'] == period]
                if len(matches) != 1:
                    raise ValueError(f'{symbol}/{section}/{period}: expected one source row')
                index, row = matches[0]
                value = row[raw_key]
                if value is None or not Decimal(str(value)).is_finite():
                    raise ValueError(f'{symbol}/{metric}/{period}: no finite reference value')
                period_text = 'năm 2024' if period == '2024-YEAR' else 'năm 2023' if period == '2023-YEAR' else 'quý 1 năm 2024'
                prefix = 'CAL' if split == 'calibration' else 'FINAL'
                groups[split].append({
                    'id': f'{prefix}-{len(groups[split]) + 1:03d}',
                    'question': f'{LABELS[metric].capitalize()} {symbol} {period_text} là bao nhiêu theo snapshot?',
                    'category': 'numerical_snapshot', 'company': symbol, 'period': period,
                    'metric_code': metric, 'expected_value': str(value), 'unit': 'SOURCE_NATIVE',
                    'statement_scope': 'UNKNOWN', 'source_path': source_path,
                    'source_sha256': digest(raw),
                    'locator': {'kind': 'json_pointer', 'pointer': f'/financial_data/{section}/{index}/{raw_key}'},
                })
    assert len(groups['calibration']) == 40 and len(groups['final']) == 80
    assert not {row['question'] for row in groups['calibration']} & {row['question'] for row in groups['final']}

    extended = build_extended_reference(sources)
    cal_final_q = {row['question'] for row in groups['calibration']} | {row['question'] for row in groups['final']}
    assert not cal_final_q & {row['question'] for row in extended}

    OUTPUT.mkdir(parents=True, exist_ok=True)
    hashes = {}
    all_groups = {**groups, 'extended_reference': extended}
    for split, records in all_groups.items():
        raw = ('\n'.join(json.dumps(record, ensure_ascii=False) for record in records) + '\n').encode('utf8')
        (OUTPUT / (split + '.jsonl')).write_bytes(raw)
        hashes[split] = digest(raw)
    manifest = {
        'schema_version': 'finmind-qa-snapshot-v1', 'purpose': 'snapshot regression reference',
        'financial_truth_certified': False, 'formal_b3_acceptance_approved': False,
        'counts': {'calibration': 40, 'final': 80, 'extended_reference': len(extended)},
        'files_sha256': hashes, 'sources': sources,
        'limitations': [
            'SOURCE_NATIVE and UNKNOWN scope are retained from unverified source metadata.',
            'calibration and final cover numerical snapshot lookup; extended_reference covers S1 2025 snapshot, News event provenance, and router challenge/refusal cases.',
            'Final answers must stay out of retrieval queries, prompts and parameter tuning.',
        ],
    }
    (OUTPUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(f'Created 40 calibration + 80 final + {len(extended)} extended_reference QA items with source hashes and JSON locators.')


if __name__ == '__main__':
    build()
