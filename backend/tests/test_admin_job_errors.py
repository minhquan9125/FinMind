import logging

import httpx

from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.job_errors import describe_error, failure_fields
from tests.test_admin_ingestion import article


def test_crawl_failure_persists_original_message_and_phase(tmp_path, caplog):
    queue = Queue(tmp_path)
    ident, _ = queue.create_job('CRAWL', 'operator')
    def failed(_):
        raise ValueError('Unexpected FireAnt posts response (expected a list)')
    with caplog.at_level(logging.ERROR):
        crawl_job(queue, ident, failed)
    job = queue.get_job(ident)
    assert job['status'] == 'FAILED'
    detail = job['details']['error_detail']
    assert detail['message'] == 'Unexpected FireAnt posts response (expected a list)'
    assert detail['phase'] == 'COLLECTING'
    assert detail['provider'] == 'fireant'
    assert detail['occurred_at']
    assert ident in caplog.text and 'Traceback' in caplog.text


def test_save_failure_is_not_misreported_as_collection_failure(tmp_path, monkeypatch):
    queue = Queue(tmp_path)
    ident, _ = queue.create_job('CRAWL', 'operator')
    def failed(*args): raise ValueError('JOB_NOT_RUNNING')
    monkeypatch.setattr(queue, 'save_article', failed)
    crawl_job(queue, ident, lambda _: ([article()], []))
    details = queue.get_job(ident)['details']
    assert details['error_detail']['code'] == 'JOB_NOT_RUNNING'
    assert details['error_detail']['phase'] == details['phase'] == 'SAVING_ARTICLES'
    assert details['fetched'] == 1


def test_retry_clears_the_previous_failure_details(tmp_path):
    queue = Queue(tmp_path)
    ident, _ = queue.create_job('CRAWL', 'operator')
    def failed(_): raise ValueError('Failed listing')
    crawl_job(queue, ident, failed)
    queue.resume_job(ident, 'operator')
    assert 'error_detail' not in queue.get_job(ident)['details']
    crawl_job(queue, ident, lambda _: ([], []))
    assert queue.get_job(ident)['status'] == 'COMPLETED'
    assert 'error_detail' not in queue.get_job(ident)['details']


def test_http_error_keeps_status_but_removes_credentials_query_and_tokens(caplog):
    request = httpx.Request('GET', 'https://user:private-password@fireant.vn/posts?token=private-token')
    response = httpx.Response(429, request=request)
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        fields = failure_fields(exc, 'LISTING', job_id='job-test', provider='fireant')
    assert fields['error_detail']['http_status'] == 429
    assert '429' in fields['error_detail']['message']
    text = str(fields) + caplog.text
    assert 'private-password' not in text and 'private-token' not in text


def test_connection_and_named_secrets_are_redacted_in_saved_details_and_logs(caplog):
    try:
        raise RuntimeError('postgres://sensitive@host/db password=hidden Authorization: Bearer credential api_key=private')
    except RuntimeError as exc:
        fields = failure_fields(exc, 'INDEXING', job_id='index-test')
    text = str(fields) + caplog.text
    for secret in ['sensitive', 'hidden', 'credential', 'api_key=private']:
        assert secret not in text
    assert describe_error(ValueError(), 'COLLECTING')['message']
