import io
from types import SimpleNamespace
import zipfile

import pytest

from src.documents import admin_news_ocr as ocr
from src.documents.admin_ingestion import Queue, auto_review_reasons, crawl_job


def source_queue(tmp_path):
    q = Queue(tmp_path)
    job, _ = q.create_job('CRAWL', 'admin')
    q.update_job(job, 'RUNNING')
    payload = {'title': 'Thông báo kiểm thử', 'content': 'Xem tệp đính kèm',
               'source': 'fireant', 'url': 'https://fireant.vn/bai-viet/test/123',
               'raw': {'files': [{'fileName': 'report.pdf', 'fileContentUrl': 'https://mobiv2.fireant.vn/file/123'}]}}
    aid, _ = q.save_article(job, payload)
    q.update_job(job, 'COMPLETED')
    return q, aid, payload


def test_ocr_revision_preserves_source_and_requires_review(tmp_path, monkeypatch):
    q, aid, original = source_queue(tmp_path)
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(b'%PDF-fixture'))
    monkeypatch.setattr(ocr, 'extract_file', lambda *args: [{'page_number': 1, 'text': 'Đủ nội dung để đọc', 'method': 'pdf_text'}])
    job, _ = q.create_job('OCR', 'admin', article_ids=[aid])
    ocr.ocr_job(q, job)
    result = q.get_job(job)
    assert result['status'] == 'COMPLETED'
    new = q.article(result['details']['article_id'])
    assert q.article(aid)['payload'] == original
    assert q.article(aid)['status'] == 'SUPERSEDED'
    assert new['status'] == 'PENDING'
    assert 'Đủ nội dung để đọc' in new['payload']['content']
    assert 'OCR_REVIEW_REQUIRED' in auto_review_reasons(new['payload'])


def test_failed_ocr_does_not_replace_source(tmp_path, monkeypatch):
    q, aid, original = source_queue(tmp_path)
    def fail(*args): raise ValueError('TESSERACT_NOT_AVAILABLE')
    monkeypatch.setattr(ocr, 'download', fail)
    job, _ = q.create_job('OCR', 'admin', article_ids=[aid])
    ocr.ocr_job(q, job)
    assert q.get_job(job)['status'] == 'FAILED'
    assert q.article(aid)['status'] == 'PENDING'
    assert q.article(aid)['payload'] == original


def test_cannot_approve_attachment_intro_before_extraction(tmp_path):
    q, aid, _ = source_queue(tmp_path)
    with pytest.raises(ValueError, match='SOURCE_TEXT_EXTRACTION_REQUIRED'):
        q.review(aid, 'APPROVED', 'Thử duyệt', 'admin')
    assert q.article(aid)['status'] == 'PENDING'


def test_inline_image_requires_ocr_even_with_intro_text():
    payload = {'content': 'Lời giới thiệu cho tài liệu trong ảnh. ' * 10,
               'raw': {'content': '<p>Giới thiệu</p><img src="https://images.fireant.vn/a.png">'}}
    assert 'OCR_REQUIRED' in auto_review_reasons(payload)


@pytest.mark.parametrize('url', ['http://fireant.vn/a', 'https://127.0.0.1/a',
                                  'https://fireant.vn.evil.test/a', 'https://fireant.vn:8443/a',
                                  'http://cafef.vn/a.pdf', 'https://cafef.vn.evil.test/a.pdf',
                                  'https://other.mediacdn.vn/a.pdf'])
def test_download_rejects_untrusted_urls(url):
    with pytest.raises(ValueError): ocr.checked_url(url)


@pytest.mark.parametrize('url', [
    'https://mobiv2.fireant.vn/News/NewsAttachedFile/123',
    'https://cafefnew.mediacdn.vn/download/011226/vcb-nghi-quyet.pdf',
    'https://s.cafef.vn/report/2026/bctc.pdf',
])
def test_download_accepts_approved_provider_hosts(url):
    assert ocr.checked_url(url) == url


def test_native_pdf_reuses_existing_extractor_without_tesseract(tmp_path, monkeypatch):
    path = tmp_path / 'input.bin'; path.write_bytes(b'%PDF-fixture')
    reused = SimpleNamespace(count_pdf_pages=lambda p: 1,
                             extract_native_pages=lambda p: ['Native text'], native_text_usable=lambda t: True)
    monkeypatch.setattr(ocr, 'engine', lambda: reused)
    monkeypatch.setattr(ocr, 'executable', lambda *args: None)
    assert ocr.extract_file(path, tmp_path)[0]['method'] == 'pdf_text'


def test_image_reuses_existing_tesseract_functions(tmp_path, monkeypatch):
    from PIL import Image
    path = tmp_path / 'image.bin'; Image.new('RGB', (10, 10), 'white').save(path, format='PNG')
    reused = SimpleNamespace(native_text_usable=lambda t: False,
                             preprocess_for_tesseract=lambda p: p,
                             run_tesseract=lambda p, exe, lang, psm: 'OCR tiếng Việt')
    monkeypatch.setattr(ocr, 'engine', lambda: reused)
    monkeypatch.setattr(ocr, 'executable', lambda *args: 'existing-engine')
    assert ocr.extract_file(path, tmp_path)[0] == {'page_number': 1, 'text': 'OCR tiếng Việt', 'method': 'tesseract'}


def test_recheck_extracts_v2_held_article_to_pending(tmp_path, monkeypatch):
    q, aid, _ = source_queue(tmp_path)
    q.auto_review('initial')
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(b'%PDF-fixture'))
    monkeypatch.setattr(ocr, 'extract_file', lambda *args: [{'page_number': 1, 'text': 'Nội dung ảnh', 'method': 'tesseract'}])
    job, _ = q.create_job('RECHECK', 'admin')
    ocr.recheck_job(q, job)
    result = q.get_job(job)
    assert result['status'] == 'COMPLETED'
    assert result['details']['completed'] == 1
    assert result['details']['extracted'] == 1
    assert result['details']['approved'] == 0
    revision = result['details']['results'][0]['article_id']
    assert q.article(revision)['status'] == 'PENDING'
    assert q.article(aid)['status'] == 'SUPERSEDED'


def test_recheck_continues_after_file_error_and_preserves_failed_source(tmp_path, monkeypatch):
    q, aid, payload = source_queue(tmp_path)
    crawl, _ = q.create_job('CRAWL', 'admin'); q.update_job(crawl, 'RUNNING')
    other = {**payload, 'title': 'Bài lỗi', 'raw': {'files': [{'fileContentUrl': 'https://mobiv2.fireant.vn/fail'}]}}
    other_id, _ = q.save_article(crawl, other); q.update_job(crawl, 'COMPLETED')
    q.auto_review('initial')
    def download(url, path):
        if url.endswith('fail'): raise ValueError('FILE_UNREADABLE')
        path.write_bytes(b'%PDF-fixture')
    monkeypatch.setattr(ocr, 'download', download)
    monkeypatch.setattr(ocr, 'extract_file', lambda *args: [{'page_number': 1, 'text': 'OCR result', 'method': 'tesseract'}])
    job, _ = q.create_job('RECHECK', 'admin')
    ocr.recheck_job(q, job)
    result = q.get_job(job)
    assert result['status'] == 'PARTIAL'
    assert result['details']['completed'] == 2
    assert result['details']['extracted'] == 1
    assert result['details']['errors'][0]['article_id'] == other_id
    assert q.article(other_id)['status'] == 'QUARANTINED'
    assert q.article(other_id)['payload'] == other


def test_recheck_does_not_override_manual_hold(tmp_path):
    q, aid, _ = source_queue(tmp_path)
    q.review(aid, 'QUARANTINED', 'Cần người kiểm tra', 'human-reviewer')
    with pytest.raises(ValueError, match='NO_AUTOMATICALLY_HELD_ARTICLES'):
        q.create_job('RECHECK', 'admin')


def test_interrupted_recheck_cannot_save_revision(tmp_path, monkeypatch):
    q, aid, _ = source_queue(tmp_path); q.auto_review('initial')
    job, _ = q.create_job('RECHECK', 'admin')
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(b'%PDF-fixture'))
    def extract(*args):
        q.interrupt(job, 'admin')
        return [{'page_number': 1, 'text': 'OCR', 'method': 'tesseract'}]
    monkeypatch.setattr(ocr, 'extract_file', extract)
    ocr.recheck_job(q, job)
    assert q.get_job(job)['status'] == 'INTERRUPTED'
    assert q.article(aid)['status'] == 'QUARANTINED'
    assert q.article_count('PENDING') == 0


def test_legacy_worker_replacement_is_not_a_rejection(tmp_path):
    q, aid, payload = source_queue(tmp_path)
    job, _ = q.create_job('OCR', 'admin', article_ids=[aid]); q.update_job(job, 'RUNNING')
    revision = q.save_ocr_revision(job, aid, {**payload, 'content':'OCR text', 'extraction':{'parent_article_id':aid}}, 'admin')
    with q.connect() as c:
        c.execute("UPDATE articles SET status='REJECTED' WHERE id=?", (aid,))
        c.execute('INSERT INTO reviews(article_id,actor,decision,note,created_at) VALUES(?,?,?,?,?)',
                  (aid, 'old-worker', 'REJECTED', 'Đã thay bằng bản trích xuất cần duyệt: ' + revision, 'now'))
    assert q.article(aid)['status'] == 'SUPERSEDED'
    assert q.article(aid)['replacement_article_id'] == revision
    assert q.article_count('REJECTED') == 0


def test_existing_replacements_are_migrated_without_changing_human_rejections(tmp_path):
    q, aid, payload = source_queue(tmp_path)
    job, _ = q.create_job('OCR', 'admin', article_ids=[aid]); q.update_job(job, 'RUNNING')
    revision = q.save_ocr_revision(job, aid, {**payload, 'content':'OCR text', 'extraction':{'parent_article_id':aid}}, 'admin')
    with q.connect() as c:
        c.execute('DROP TRIGGER classify_legacy_ocr_replacement')
        c.execute("UPDATE articles SET status='REJECTED' WHERE id=?", (aid,))
        c.execute("UPDATE reviews SET decision='REJECTED' WHERE article_id=?", (aid,))
    migrated = Queue(tmp_path)
    assert migrated.article(aid)['status'] == 'SUPERSEDED'
    assert migrated.article(aid)['reviews'][-1]['actor'] == 'system:ocr-status-correction'
    migrated.review(revision, 'REJECTED', 'Người duyệt từ chối nội dung', 'human')
    assert Queue(tmp_path).article(revision)['status'] == 'REJECTED'


def test_recheck_approves_quarantined_ocr_revision_with_valid_extracted_text(tmp_path):
    q = Queue(tmp_path)
    crawl, _ = q.create_job('CRAWL', 'admin')
    q.update_job(crawl, 'RUNNING')
    extracted_text = 'Ngân hàng TMCP Kỹ thương Việt Nam thông báo quyết định sửa đổi nội dung vốn điều lệ. ' * 3
    payload = {
        'title': 'TCB: Thông báo quyết định của NHNN về việc sửa đổi vốn điều lệ',
        'content': 'Xem tệp đính kèm\n\n[report.pdf — trang 1]\n' + extracted_text,
        'source': 'fireant',
        'url': 'https://fireant.vn/bai-viet/tcb-thong-bao/999',
        'published_at': '2026-12-03T16:46:01+07:00',
        'symbols': ['TCB'],
        'raw': {'type': 1, 'postID': 999, 'files': [{'fileName': 'report.pdf', 'fileContentUrl': 'https://mobiv2.fireant.vn/file/999'}]},
        'extraction': {
            'parent_article_id': 'parent-999',
            'requires_review': True,
            'files': [{'name': 'report.pdf', 'pages': [{'page_number': 1, 'text': extracted_text, 'method': 'pdf_text'}]}],
        },
    }
    aid, _ = q.save_article(crawl, payload)
    q.update_job(crawl, 'COMPLETED')
    q.review(aid, 'QUARANTINED', 'source-quality-v2: OCR_REVIEW_REQUIRED', 'auto:initial')

    job, _ = q.create_job('RECHECK', 'admin')
    ocr.recheck_job(q, job)
    result = q.get_job(job)
    assert result['status'] == 'COMPLETED'
    assert result['details']['approved'] == 1
    assert q.article(aid)['status'] == 'APPROVED'


def _build_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_crawl_job_extracts_zip_bundle_of_pdfs_without_partial_error(tmp_path, monkeypatch):
    zip_bytes = _build_zip_bytes({
        '__MACOSX/._ignored.pdf': b'junk',
        'sub/20261210 - TCB - BCKQ ESOP - NGUYEN ANH TUAN.pdf': b'%PDF-1.4-first',
        '../../20261210 - TCB - BCKQ ESOP - NGUYEN THI TRA MY.pdf': b'%PDF-1.4-second',
    })
    reused = SimpleNamespace(
        count_pdf_pages=lambda p: 1,
        extract_native_pages=lambda p: [
            'Báo cáo kết quả giao dịch cổ phiếu ESOP người nội bộ Techcombank A.'
            if b'first' in p.read_bytes()
            else 'Báo cáo kết quả giao dịch cổ phiếu ESOP người nội bộ Techcombank B.'
        ],
        native_text_usable=lambda t: True,
    )
    monkeypatch.setattr(ocr, 'engine', lambda: reused)
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(zip_bytes))

    article_payload = {
        'title': 'TCB: Báo cáo kết quả giao dịch cổ phiếu ESOP của Người nội bộ',
        'content': 'Các tập tin đính kèm:',
        'source': 'fireant',
        'url': 'https://fireant.vn/bai-viet/tcb-esop/38400001',
        'published_at': '2026-12-10T18:37:45+07:00',
        'symbols': ['TCB'],
        'raw': {
            'type': 1,
            'postID': 38400001,
            'files': [{'fileName': 'AttachedFile.zip', 'fileContentUrl': 'https://mobiv2.fireant.vn/News/NewsAttachedFile/1931611'}],
        },
    }
    q = Queue(tmp_path)
    job_id, _ = q.create_job('CRAWL', 'scheduler')
    crawl_job(q, job_id, collector=lambda limit: ([article_payload], []), notify=False)

    finished = q.get_job(job_id)
    assert finished['status'] == 'COMPLETED'
    assert finished['details']['errors'] == []
    assert finished['details']['extracted'] == 1
    rev_id = finished['details']['results'][0]['article_id']
    rev = q.article(rev_id)
    assert rev['status'] == 'PENDING'
    files = rev['payload']['extraction']['files']
    assert [f['name'] for f in files] == [
        '20261210 - TCB - BCKQ ESOP - NGUYEN ANH TUAN.pdf',
        '20261210 - TCB - BCKQ ESOP - NGUYEN THI TRA MY.pdf',
    ]
    assert all(f['archive_name'] == 'AttachedFile.zip' for f in files)
    assert '[20261210 - TCB - BCKQ ESOP - NGUYEN ANH TUAN.pdf — trang 1]' in rev['payload']['content']
    assert '[20261210 - TCB - BCKQ ESOP - NGUYEN THI TRA MY.pdf — trang 1]' in rev['payload']['content']


def test_extract_file_directly_handles_zip_with_pdf_and_image(tmp_path, monkeypatch):
    from PIL import Image

    img_buf = io.BytesIO()
    Image.new('RGB', (10, 10), 'white').save(img_buf, format='PNG')
    zip_path = tmp_path / 'bundle.zip'
    zip_path.write_bytes(_build_zip_bytes({
        '01.pdf': b'%PDF-native',
        '02.png': img_buf.getvalue(),
    }))
    reused = SimpleNamespace(
        count_pdf_pages=lambda p: 1,
        extract_native_pages=lambda p: ['Trang PDF có sẵn chữ dài hợp lệ'],
        native_text_usable=lambda t: bool(t and len(t) > 10),
        preprocess_for_tesseract=lambda p: p,
        run_tesseract=lambda p, exe, lang, psm: 'Trang ảnh OCR tiếng Việt',
    )
    monkeypatch.setattr(ocr, 'engine', lambda: reused)
    monkeypatch.setattr(ocr, 'executable', lambda *args: 'existing-engine')

    pages = ocr.extract_file(zip_path, tmp_path / 'work')
    assert pages == [
        {'page_number': 1, 'text': 'Trang PDF có sẵn chữ dài hợp lệ', 'method': 'pdf_text'},
        {'page_number': 2, 'text': 'Trang ảnh OCR tiếng Việt', 'method': 'tesseract'},
    ]


def test_recheck_recovers_quarantined_zip_attachment_article(tmp_path, monkeypatch):
    q = Queue(tmp_path)
    crawl_id, _ = q.create_job('CRAWL', 'scheduler')
    q.update_job(crawl_id, 'RUNNING')
    payload = {
        'title': 'TCB: Báo cáo kết quả giao dịch cổ phiếu ESOP của Người nội bộ',
        'content': 'Các tập tin đính kèm:',
        'source': 'fireant',
        'url': 'https://fireant.vn/bai-viet/tcb-esop/38400002',
        'published_at': '2026-12-10T18:39:27+07:00',
        'symbols': ['TCB'],
        'raw': {
            'type': 1,
            'postID': 38400002,
            'files': [{'fileName': 'AttachedFile.zip', 'fileContentUrl': 'https://mobiv2.fireant.vn/News/NewsAttachedFile/1931617'}],
        },
    }
    aid, _ = q.save_article(crawl_id, payload)
    q.review(aid, 'QUARANTINED', 'source-preprocess-v1: Đọc nguồn thất bại: UnidentifiedImageError', 'auto:crawl:' + crawl_id)
    q.update_job(crawl_id, 'PARTIAL')

    zip_bytes = _build_zip_bytes({'esop.pdf': b'%PDF-1.4-recovered'})
    reused = SimpleNamespace(
        count_pdf_pages=lambda p: 1,
        extract_native_pages=lambda p: ['Nội dung báo cáo ESOP sau khi giải nén ZIP thành công.'],
        native_text_usable=lambda t: True,
    )
    monkeypatch.setattr(ocr, 'engine', lambda: reused)
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(zip_bytes))

    recheck_id, _ = q.create_job('RECHECK', 'admin')
    ocr.recheck_job(q, recheck_id)
    res = q.get_job(recheck_id)
    assert res['status'] == 'COMPLETED'
    assert res['details']['extracted'] == 1
    assert q.article(aid)['status'] == 'SUPERSEDED'
    rev_id = res['details']['results'][0]['article_id']
    assert q.article(rev_id)['status'] == 'PENDING'


def test_zip_security_guards_reject_nested_oversized_ooxml_and_excess_files(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()

    nested_inner = _build_zip_bytes({'a.pdf': b'%PDF-1.4'})
    nested_outer = tmp_path / 'nested.zip'
    nested_outer.write_bytes(_build_zip_bytes({'inner.zip': nested_inner}))
    with pytest.raises(ValueError, match='OCR_NESTED_ARCHIVE_NOT_SUPPORTED'):
        ocr.extract_file(nested_outer, work)

    docx_like = tmp_path / 'fake.docx'
    docx_like.write_bytes(_build_zip_bytes({'[Content_Types].xml': b'<Types/>', 'word/document.xml': b'<w/>'}))
    with pytest.raises(ValueError, match='OCR_OFFICE_DOCUMENT_NOT_SUPPORTED'):
        ocr.extract_file(docx_like, work)

    too_many = tmp_path / 'many.zip'
    too_many.write_bytes(_build_zip_bytes({f'f{i}.pdf': b'%PDF-1.4' for i in range(11)}))
    with pytest.raises(ValueError, match='OCR_EXCEEDS_10_FILES'):
        ocr.extract_file(too_many, work)

    empty_zip = tmp_path / 'empty.zip'
    empty_zip.write_bytes(_build_zip_bytes({'__MACOSX/.DS_Store': b'ignored'}))
    with pytest.raises(ValueError, match='OCR_ZIP_EMPTY'):
        ocr.extract_file(empty_zip, work)

    monkeypatch.setattr(ocr, 'MAX_ZIP_TOTAL_BYTES', 32)
    bomb_zip = tmp_path / 'bomb.zip'
    bomb_zip.write_bytes(_build_zip_bytes({'big.pdf': b'%PDF-' + (b'A' * 100)}))
    with pytest.raises(ValueError, match='OCR_ZIP_EXCEEDS_50_MB'):
        ocr.extract_file(bomb_zip, work)

