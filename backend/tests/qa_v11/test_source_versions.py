"""Persist and reopen actual ingest records in a disposable SQLite queue."""
from copy import deepcopy
from io import BytesIO
import pytest
from reportlab.pdfgen.canvas import Canvas

from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.chunking import Page, build_chunks, extract_pages


def source(url='https://fireant.vn/bai-viet/qa/123', company='FPT'):
    return {
        'source': 'fireant', 'url': url, 'title': 'Báo cáo test cùng tên',
        'content': f'{company} công bố báo cáo. Nội dung tài liệu được lưu nguyên vẹn.',
        'published_at': '2026-11-05T07:00:00+07:00', 'symbols': [company],
        'raw': {'original': 'fixture source'},
    }


def ingest(queue, payload):
    job, _ = queue.create_job('CRAWL', 'qa-operator')
    crawl_job(queue, job, lambda limit: ([deepcopy(payload)], []))
    assert queue.get_job(job)['status'] == 'COMPLETED'
    return job


def test_identical_document_and_changed_revision_keep_original(tmp_path):
    queue = Queue(tmp_path)
    first = source()
    ingest(queue, first)
    original_id = queue.articles()[0]['id']
    original = queue.article(original_id)
    repeated = ingest(queue, first)
    assert queue.get_job(repeated)['details']['duplicates'] == 1
    assert queue.article_count() == 1
    revised = {**first, 'content': first['content'] + ' Nội dung mới của phiên 2.'}
    ingest(queue, revised)
    reopened = Queue(tmp_path)
    assert reopened.article_count() == 2
    records = [reopened.article(item['id']) for item in reopened.articles()]
    assert len({item['digest'] for item in records}) == 2
    assert reopened.article(original_id) == original
    assert {item['payload']['content'] for item in records} == {first['content'], revised['content']}
    assert all(item['payload']['url'] == first['url'] for item in records)
    assert all(item['payload']['published_at'] == first['published_at'] for item in records)


def test_same_title_different_urls_preserve_both_sources(tmp_path):
    queue = Queue(tmp_path)
    one = source()
    two = source('https://fireant.vn/bai-viet/qa/456', 'VCB')
    ingest(queue, one)
    ingest(queue, two)
    reopened = Queue(tmp_path)
    assert reopened.article_count() == 2
    records = [reopened.article(item['id']) for item in reopened.articles()]
    assert len({item['id'] for item in records}) == 2
    assert len({item['digest'] for item in records}) == 2
    assert {(item['payload']['url'], tuple(item['payload']['symbols']), item['payload']['content'])
            for item in records} == {(one['url'], ('FPT',), one['content']), (two['url'], ('VCB',), two['content'])}


def test_blank_first_page_keeps_only_second_page_with_locator():
    chunks = build_chunks([Page(page=1, text=''), Page(page=2, text='Nội dung trang hai có nguồn.')],
                          chunk_words=130, chunk_stride=100)
    assert len(chunks) == 1
    assert chunks[0].text == 'Nội dung trang hai có nguồn.'
    assert chunks[0].page == 2
    assert chunks[0].char_start == 0
    assert chunks[0].char_end == len(chunks[0].text)


def test_whitespace_only_page_does_not_create_empty_chunk():
    pdf = BytesIO()
    canvas = Canvas(pdf)
    canvas.drawString(50, 750, '   ')
    canvas.showPage()
    canvas.drawString(50, 750, 'Page two reference text.')
    canvas.save()
    pages = extract_pages(pdf.getvalue())
    assert len(pages) == 2 and pages[0].text == ''
    chunks = build_chunks(pages, chunk_words=130, chunk_stride=100)
    assert len(chunks) == 1
    assert all(chunk.text.strip() for chunk in chunks)
    assert chunks[0].page == 2
    assert chunks[0].text == 'Page two reference text.'


def approved_provider_article():
    item = source()
    item['content'] = 'FPT công bố thông tin trong báo cáo đã được đối chiếu với nguồn. ' * 8
    item['raw'] = {'type': 1, 'postID': 123}
    return item


def reviewed(tmp_path, item):
    queue = Queue(tmp_path)
    ingest(queue, item)
    result = queue.auto_review('qa-review')
    record = Queue(tmp_path).article(queue.articles()[0]['id'])
    return queue, result, record


@pytest.mark.parametrize('unapproved_url', [
    'https://unapproved.example.com/report', 'http://fireant.vn/bai-viet/qa/123',
    'https://fireant.vn.evil.example/bai-viet/qa/123',
])
def test_unapproved_source_cannot_be_promoted_by_automatic_review(tmp_path, unapproved_url):
    item = approved_provider_article()
    item['url'] = unapproved_url
    queue, result, record = reviewed(tmp_path, item)
    assert result == {'approved': 0, 'quarantined': 1}
    assert record['status'] == 'QUARANTINED'
    assert 'UNCONFIRMED_PROVIDER_SOURCE' in record['reviews'][-1]['note']
    assert queue.selection()['approved_ids'] == []
    with pytest.raises(ValueError, match='NOT_APPROVED'):
        queue.create_job('INDEX', 'qa-indexer', article_ids=[record['id']])


@pytest.mark.parametrize('missing', ['published_at', 'symbols'])
def test_missing_date_or_company_is_quarantined_with_reason(tmp_path, missing):
    item = approved_provider_article()
    item.pop(missing)
    queue, result, record = reviewed(tmp_path, item)
    assert result == {'approved': 0, 'quarantined': 1}
    assert record['status'] == 'QUARANTINED'
    assert record['reviews'][-1]['note'] != 'source-quality-v2: PROVIDER_BODY_DATE_CHECKS_PASSED'
    assert queue.selection()['approved_ids'] == []
    assert missing not in record['payload']


def test_invalid_publication_date_requires_review_again_after_correction(tmp_path):
    item = approved_provider_article()
    item['published_at'] = '2026-02-31T07:00:00+07:00'
    queue, result, record = reviewed(tmp_path, item)
    assert result == {'approved': 0, 'quarantined': 1}
    assert 'UNCONFIRMED_PUBLICATION_DATE' in record['reviews'][-1]['note']
    corrected = {**item, 'published_at': '2026-02-28T07:00:00+07:00'}
    ingest(queue, corrected)
    versions = [queue.article(row['id']) for row in queue.articles()]
    new = next(row for row in versions if row['payload']['published_at'] == corrected['published_at'])
    assert new['status'] == 'PENDING'
    assert queue.article(record['id'])['status'] == 'QUARANTINED'
    queue.auto_review('qa-recheck', [new['id']])
    assert Queue(tmp_path).article(new['id'])['status'] == 'APPROVED'
    assert Queue(tmp_path).article(record['id'])['payload']['published_at'] == item['published_at']
