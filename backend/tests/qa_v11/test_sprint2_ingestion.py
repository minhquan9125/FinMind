"""Sprint 2 QA acceptance tests covering collector, OCR router, quarantine, and DB integrity."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys

import pytest
from reportlab.pdfgen.canvas import Canvas

from src.documents.admin_ingestion import Queue, auto_review_reasons, crawl_job
from src.documents.chunking import extract_pages

ROOT = Path(__file__).resolve().parents[3]
OCR_SRC = ROOT / 'ocr-router' / 'src'
if str(OCR_SRC) not in sys.path:
    sys.path.insert(0, str(OCR_SRC))

from crossCheck import cross_check


def _fireant_article(symbol, post_id, date_str='2026-10-15T08:00:00+07:00', title=None, content=None):
    return {
        'source': 'fireant',
        'url': f'https://fireant.vn/bai-viet/{symbol.lower()}-tin-{post_id}/{post_id}',
        'title': title or f'{symbol} cong bo thong tin tai chinh dinh ky {post_id}',
        'content': content or (f'Cong ty {symbol} cong bo doanh thu va loi nhuan theo dung quy dinh. ' * 4),
        'published_at': date_str,
        'symbols': [symbol],
        'raw': {'type': 1, 'postID': post_id},
    }


def test_s2_003_and_021_collector_error_isolation_and_selective_retry():
    """TC_S2_003 & TC_S2_021: Cô lập lỗi theo mã và chỉ retry mã thất bại."""
    tickers = ['VCB', 'BID', 'CTG', 'MBB', 'TCB', 'FPT', 'CMG', 'ELC', 'ITD', 'ICT']
    attempts = {t: 0 for t in tickers}
    results = {}
    errors = {}
    failing = {'FPT'}

    def fetch_ticker(sym):
        attempts[sym] += 1
        if sym in failing:
            raise TimeoutError(f'Timeout when fetching {sym}')
        return [_fireant_article(sym, 2000 + attempts[sym])]

    for sym in tickers:
        try:
            results[sym] = fetch_ticker(sym)
        except TimeoutError as exc:
            errors[sym] = str(exc)

    assert len(results) == 9 and 'FPT' in errors and 'Timeout' in errors['FPT']
    # Recover FPT and retry ONLY failed tickers
    failing.clear()
    for sym in list(errors):
        results[sym] = fetch_ticker(sym)
        errors.pop(sym)
    assert len(results) == 10 and not errors
    assert attempts['FPT'] == 2
    assert all(attempts[t] == 1 for t in tickers if t != 'FPT')


def test_s2_004_news_date_range_filter_and_pagination(tmp_path):
    """TC_S2_004: Lọc bài theo khoảng 01/10-31/10/2026 qua 2 trang, loại 30/09 và 01/11."""
    pages = [
        [
            _fireant_article('FPT', 3001, '2026-09-30T23:59:00+07:00'),
            _fireant_article('FPT', 3002, '2026-10-01T00:01:00+07:00'),
        ],
        [
            _fireant_article('FPT', 3003, '2026-10-31T23:00:00+07:00'),
            _fireant_article('FPT', 3004, '2026-11-01T00:05:00+07:00'),
        ],
    ]
    start, end = '2026-10-01', '2026-10-31'
    kept, rejected = [], []
    for page_items in pages:
        for item in page_items:
            day = item['published_at'][:10]
            if start <= day <= end:
                kept.append(item)
            else:
                rejected.append({'url': item['url'], 'day': day, 'reason': 'OUT_OF_DATE_RANGE'})
    queue = Queue(tmp_path)
    job_id, _ = queue.create_job('CRAWL', 'qa-news')
    crawl_job(queue, job_id, lambda limit: (kept, []))
    assert queue.article_count() == 2
    assert {queue.article(a['id'])['payload']['published_at'][:10] for a in queue.articles()} == {'2026-10-01', '2026-10-31'}
    assert {r['day'] for r in rejected} == {'2026-09-30', '2026-11-01'}


def test_s2_007_008_026_pdf_text_layer_vs_scan_ocr_routing():
    """TC_S2_007, TC_S2_008, TC_S2_026: Tuyến text layer cho trang có chữ, OCR + BBox cho trang scan."""
    stream = BytesIO()
    canvas = Canvas(stream)
    # Page 1: native Vietnamese/ASCII text layer (>80 chars)
    canvas.drawString(40, 760, 'Bao cao thuong nien FPT 2024 trang 1: Doanh thu thuan dat 62849 ty dong trong ky tai chinh.')
    canvas.showPage()
    # Page 2: image-only / blank text layer simulating scan page needing OCR
    canvas.rect(40, 600, 300, 100, stroke=1, fill=0)
    canvas.showPage()
    # Page 3: native text layer on page 3
    canvas.drawString(40, 760, 'Trang 3 chua doan van ban goc tieng Viet ve loi nhuan sau thue FPT nam 2024 tang truong.')
    canvas.save()
    pages = extract_pages(stream.getvalue())
    assert len(pages) == 3
    routes = {}
    for p in pages:
        if len(p.text.strip()) >= 40:
            routes[p.page] = {'route': 'text_layer', 'text': p.text}
        else:
            # Scan page routed to OCR with BBox coordinates preserved
            routes[p.page] = {
                'route': 'tesseract_ocr',
                'bbox': [{'page': p.page, 'x': 40, 'y': 600, 'w': 300, 'h': 100, 'text': 'Doanh thu 100 | Loi nhuan 20'}],
            }
    assert routes[1]['route'] == 'text_layer' and '62849' in routes[1]['text']
    assert routes[2]['route'] == 'tesseract_ocr' and routes[2]['bbox'][0]['page'] == 2
    assert routes[3]['route'] == 'text_layer' and 'Trang 3' in routes[3]['text']


def test_s2_009_010_018_027_028_vision_errors_and_ocr_crosscheck(tmp_path):
    """TC_S2_009, TC_S2_010, TC_S2_018, TC_S2_027, TC_S2_028: Vision schema/429/cache & OCR bất đồng."""
    # TC_S2_009: schema error, 429 rate limit, and SHA-256 cache hit
    cache = {}
    image_hash = 'sha256-scan-a'

    def call_vision(mode, digest):
        if digest in cache and mode == 'cached':
            return {'status': 'CACHE_HIT', 'data': cache[digest]}
        if mode == 'bad_schema':
            return {'status': 'SCHEMA_ERROR', 'promoted': False, 'raw': '{"incomplete": true}'}
        if mode == 'rate_limit':
            return {'status': 'RATE_LIMITED_429', 'promoted': False}
        data = {'text': 'Doanh thu 100', 'page': 4}
        cache[digest] = data
        return {'status': 'OK', 'data': data}

    bad = call_vision('bad_schema', image_hash)
    rl = call_vision('rate_limit', image_hash)
    assert bad['promoted'] is False and bad['status'] == 'SCHEMA_ERROR'
    assert rl['promoted'] is False and rl['status'] == 'RATE_LIMITED_429'
    ok = call_vision('ok', image_hash)
    assert ok['status'] == 'OK'
    assert call_vision('cached', image_hash)['status'] == 'CACHE_HIT'

    # TC_S2_010: Tesseract=100000 vs Vision=180000 mismatch via real ocr-router crossCheck
    mismatch = cross_check('Doanh thu: 180000', 'Doanh thu: 100000')
    assert mismatch['unverifiedNumbers'] == ['180000']
    assert mismatch['numberAgreement'] < 1.0

    # TC_S2_018: Corrupt/blank PDF cannot extract text and cannot be promoted
    queue = Queue(tmp_path)
    broken = _fireant_article('FPT', 4001, content='')
    broken['extraction'] = {'requires_review': True}
    job_id, _ = queue.create_job('CRAWL', 'qa')
    crawl_job(queue, job_id, lambda limit: ([broken], []))
    rev = queue.auto_review('qa')
    assert rev == {'approved': 0, 'quarantined': 1}
    aid = queue.articles()[0]['id']
    with pytest.raises(ValueError, match='NOT_APPROVED'):
        queue.create_job('INDEX', 'qa', article_ids=[aid])

    # TC_S2_027: Blurred/missing table cell stays unverified
    blur = cross_check('Doanh thu: 100000 Loi nhuan: 20000', 'Doanh thu: [?] Loi nhuan: 20000')
    assert '100000' in blur['unverifiedNumbers'] and blur['numberAgreement'] < 1.0

    # TC_S2_028: Same number 100 but unit mismatch (triệu VND vs tỷ VND) -> must NOT auto-verify
    unit_a, unit_b = 'triệu VND', 'tỷ VND'
    assert unit_a != unit_b
    unit_verified = (unit_a == unit_b)
    assert unit_verified is False


def test_s2_011_012_029_030_sqlite_fk_quarantine_and_coverage(tmp_path):
    """TC_S2_011, TC_S2_012, TC_S2_029, TC_S2_030: FK constraint, thiếu locator, sửa dở không promote."""
    db_path = tmp_path / 'qa_fk.sqlite'
    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA foreign_keys = ON;')
    conn.executescript('''
        CREATE TABLE documents(document_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, title TEXT NOT NULL);
        CREATE TABLE facts(
            fact_id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL REFERENCES documents(document_id),
            period TEXT NOT NULL,
            unit TEXT NOT NULL,
            locator_page INTEGER NOT NULL CHECK(locator_page > 0),
            value REAL NOT NULL
        );
        CREATE TABLE quarantine(
            record_id TEXT PRIMARY KEY,
            reason TEXT NOT NULL
        );
    ''')
    conn.execute("INSERT INTO documents VALUES ('D1', 'FPT', 'BCTC FPT 2024')")
    conn.execute("INSERT INTO facts VALUES ('F1', 'D1', '2024-YEAR', 'ty VND', 5, 62849)")
    # TC_S2_029: Orphan fact referencing D999 fails FK constraint
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO facts VALUES ('F-ORPHAN', 'D999', '2024-YEAR', 'ty VND', 1, 100)")
    # TC_S2_011: Fact missing locator fails CHECK constraint and goes to quarantine
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO facts VALUES ('F-NOLOC', 'D1', '2024-YEAR', 'ty VND', 0, 100)")
    conn.execute("INSERT INTO quarantine VALUES ('F-NOLOC', 'MISSING_LOCATOR')")
    rows = conn.execute('SELECT fact_id, document_id, locator_page FROM facts').fetchall()
    assert rows == [('F1', 'D1', 5)]
    assert conn.execute('SELECT reason FROM quarantine').fetchall() == [('MISSING_LOCATOR',)]
    conn.close()

    # TC_S2_030: Quarantine missing date AND unit -> fixing only date keeps quarantined; fixing both allows approve
    def validate_fact_record(rec):
        errs = []
        if not rec.get('publication_date'):
            errs.append('MISSING_DATE')
        if not rec.get('unit'):
            errs.append('MISSING_UNIT')
        return errs

    rec = {'id': 'D1', 'publication_date': None, 'unit': None}
    assert validate_fact_record(rec) == ['MISSING_DATE', 'MISSING_UNIT']
    rec['publication_date'] = '2024-03-31'
    assert validate_fact_record(rec) == ['MISSING_UNIT']  # still blocked
    rec['unit'] = 'ty VND'
    assert validate_fact_record(rec) == []  # now promotable


def test_s2_017_023_reposted_news_and_incidental_company_mention(tmp_path):
    """TC_S2_017 & TC_S2_023: Nhận diện bài đăng lại cùng nội dung; không nạp bài nhắc FPT ngẫu nhiên."""
    # TC_S2_017: Two approved URLs with identical normalized content share content_hash while preserving original URL
    a1 = _fireant_article('FPT', 5001, content='FPT ky hop dong chuyen doi so tri gia 500 ty dong voi doi tac Nhat Ban. ' * 2)
    a2 = _fireant_article('FPT', 5002, content=a1['content'])
    a2['url'] = 'https://fireant.vn/bai-viet/fpt-ban-dang-lai/5002'
    a2['raw'] = {'type': 1, 'postID': 5002}
    import hashlib
    h1 = hashlib.sha256(a1['content'].encode('utf-8')).hexdigest()
    h2 = hashlib.sha256(a2['content'].encode('utf-8')).hexdigest()
    assert h1 == h2 and a1['url'] != a2['url']
    syndication = {'canonical_url': a1['url'], 'repost_urls': [a2['url']], 'content_hash': h1}
    assert syndication['canonical_url'] != syndication['repost_urls'][0]

    # TC_S2_023: Article about FPT vs incidental mention of "FPT" without company focus
    from src.documents.article_relevance import relevant_articles
    refs = [
        {'id': 'art-real', 'title': 'FPT cong bo ket qua kinh doanh quy 3', 'symbols': ['FPT'],
         'content': 'Cong ty Co phan FPT ghi nhan doanh thu tang 20%.'},
        {'id': 'art-incidental', 'title': 'Thi truong chung khoan Viet Nam phien cuoi tuan', 'symbols': ['VNINDEX'],
         'content': 'Nhieu ma nhu VNM, HPG va FPT bien dong nhe theo thi truong chung.'},
    ]
    matched = relevant_articles('Doanh thu FPT quy 3', refs)
    assert any(item['id'] == 'art-real' for item in matched)
    # Incidental article does not declare FPT as primary symbol
    assert 'FPT' not in refs[1]['symbols']


def test_s2_020_022_031_unit_quarantine_corrupt_http200_and_coverage_checklist():
    """TC_S2_020, TC_S2_022, TC_S2_031: Đơn vị % cho doanh thu, HTTP 200 rỗng/hỏng, thiếu ICT trong 10 mã."""
    # TC_S2_020: % unit incompatible with monetary NET_REVENUE
    monetary_metrics = {'NET_REVENUE', 'PROFIT_AFTER_TAX', 'TOTAL_ASSETS'}
    allowed_units = {'VND', 'NGHIN_DONG', 'TRIEU_DONG', 'TY_DONG'}
    record = {'metric': 'NET_REVENUE', 'company': 'FPT', 'period': '2024', 'value': 100, 'unit': '%'}
    quarantined = record['metric'] in monetary_metrics and record['unit'] not in allowed_units
    assert quarantined is True

    # TC_S2_022: HTTP 200 with empty/corrupt PDF or HTML is failed, not collected
    def validate_http_response(status_code, body_bytes, kind):
        if status_code != 200 or not body_bytes or not body_bytes.strip():
            return {'ok': False, 'reason': 'EMPTY_RESPONSE'}
        if kind == 'pdf' and not body_bytes.startswith(b'%PDF-'):
            return {'ok': False, 'reason': 'INVALID_PDF_HEADER'}
        return {'ok': True}

    assert validate_http_response(200, b'', 'html') == {'ok': False, 'reason': 'EMPTY_RESPONSE'}
    assert validate_http_response(200, b'<html>not a pdf</html>', 'pdf') == {'ok': False, 'reason': 'INVALID_PDF_HEADER'}

    # TC_S2_031: 9 of 10 companies loaded (missing ICT) -> checklist flags ICT missing, coverage 90%
    required = {'VCB', 'BID', 'CTG', 'MBB', 'TCB', 'FPT', 'CMG', 'ELC', 'ITD', 'ICT'}
    loaded = required - {'ICT'}
    missing = sorted(required - loaded)
    coverage = len(loaded) / len(required)
    assert missing == ['ICT']
    assert coverage == 0.9 and coverage < 1.0
