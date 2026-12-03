import json
from datetime import datetime, timezone

from src.documents.admin_ingestion import Queue, crawl_job
from src.documents import admin_news_ocr as ocr
from tests.test_crawl_preprocessing import article


def test_deleted_source_is_recollected_and_ocr_does_not_abort_the_crawl(tmp_path, monkeypatch):
    queue = Queue(tmp_path)
    payload = article(123)
    old, _ = queue.create_job('CRAWL', 'operator')
    queue.update_job(old, 'RUNNING')
    aid, _ = queue.save_article(old, payload)
    queue.update_job(old, 'COMPLETED')
    with queue.connect() as conn:
        conn.execute("UPDATE articles SET status='DELETED',payload=?,created_at=? WHERE id=?",
                     (json.dumps({'deleted': True, 'reason': 'NEWS_RETENTION_7D'}), '2020-01-01T00:00:00+00:00', aid))
    monkeypatch.setattr(ocr, 'download', lambda url, path: path.write_bytes(b'%PDF-fixture'))
    monkeypatch.setattr(ocr, 'extract_file', lambda *args: [
        {'page_number': 1, 'text': 'Source text extracted for human verification. '*30, 'method': 'pdf_text'}])
    ident, _ = queue.create_job('CRAWL', 'operator')
    crawl_job(queue, ident, lambda _: ([payload], []))
    job = queue.get_job(ident)
    assert job['status'] == 'COMPLETED'
    assert job['details']['extracted'] == 1
    source = queue.article(aid)
    assert source['payload'] == payload
    assert source['created_at'] != '2020-01-01T00:00:00+00:00'
    child = queue.article(source['replacement_article_id'])
    assert child['status'] == 'PENDING'  # OCR remains subject to review.


def test_retry_reviews_pending_rows_saved_before_the_failure(tmp_path):
    queue = Queue(tmp_path)
    cfg = queue.config(); cfg['auto_approve'] = True; queue.config(cfg)
    payload = article(456, 'Full news body for checking the original provider text. '*40)
    payload['published_at'] = datetime.now(timezone.utc).isoformat()
    payload['raw']['files'] = []
    ident, _ = queue.create_job('CRAWL', 'operator')
    queue.update_job(ident, 'RUNNING')
    aid, _ = queue.save_article(ident, payload)
    queue.update_job(ident, 'FAILED', error='ARTICLE_NOT_FOUND')
    queue.resume_job(ident, 'operator')
    crawl_job(queue, ident, lambda _: ([payload], []))
    assert queue.get_job(ident)['status'] == 'COMPLETED'
    assert queue.get_job(ident)['details']['duplicates'] == 1
    assert queue.article(aid)['status'] == 'APPROVED'
    # An active duplicate does not renew its retention clock on every poll.
    created = queue.article(aid)['created_at']
    next_job, _ = queue.create_job('CRAWL', 'operator')
    crawl_job(queue, next_job, lambda _: ([payload], []))
    assert queue.article(aid)['created_at'] == created


def test_recollection_never_overrides_a_live_human_rejection(tmp_path):
    queue = Queue(tmp_path)
    cfg = queue.config(); cfg['auto_approve'] = True; queue.config(cfg)
    payload = article(789, 'Full news body from the provider. '*40)
    payload['raw']['files'] = []
    ident, _ = queue.create_job('CRAWL', 'operator')
    queue.update_job(ident, 'RUNNING')
    aid, _ = queue.save_article(ident, payload)
    queue.update_job(ident, 'COMPLETED')
    queue.review(aid, 'REJECTED', 'Human review rejects this source.', 'operator')
    again, _ = queue.create_job('CRAWL', 'operator')
    crawl_job(queue, again, lambda _: ([payload], []))
    assert queue.article(aid)['status'] == 'REJECTED'


def test_digest_conflict_uses_the_existing_id_not_a_missing_generated_id(tmp_path):
    queue = Queue(tmp_path)
    payload = article(321, 'Full news body. '*40)
    ident, _ = queue.create_job('CRAWL', 'operator')
    queue.update_job(ident, 'RUNNING')
    aid, _ = queue.save_article(ident, payload)
    with queue.connect() as conn:
        conn.execute('UPDATE articles SET id=? WHERE id=?', ('legacy-id', aid))
        conn.execute('UPDATE job_articles SET article_id=? WHERE article_id=?', ('legacy-id', aid))
    actual, created = queue.save_article(ident, payload)
    assert actual == 'legacy-id' and not created
    assert queue.article(actual)['payload'] == payload


def test_admin_retry_continues_configured_review_index_publish_pipeline(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from uuid import UUID
    from fastapi import BackgroundTasks
    from src.api.routers import admin_ingestion as api
    from src.documents.admin_pipeline import run_full
    queue = Queue(tmp_path)
    ident, _ = queue.create_job('CRAWL', 'operator')
    queue.update_job(ident, 'FAILED', error='ARTICLE_NOT_FOUND')
    monkeypatch.setattr(api, 'queue', lambda: queue)
    settings = SimpleNamespace(admin_ingest_database_url='configured')
    monkeypatch.setattr(api, 'get_settings', lambda: settings)
    tasks = BackgroundTasks()
    result = asyncio.run(api.resume_job(UUID(ident), tasks, SimpleNamespace(user_id='operator')))
    assert result['status'] == 'QUEUED'
    assert len(tasks.tasks) == 1
    assert tasks.tasks[0].func is run_full
    assert tasks.tasks[0].args == (queue, ident, settings)
