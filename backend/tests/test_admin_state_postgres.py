"""Opt-in integration test against a disposable PostgreSQL database.

Run only with ADMIN_STATE_BACKEND=postgres and ADMIN_STATE_DATABASE_URL pointing
to an isolated database with the admin-state migration already applied.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.documents.admin_ingestion import Queue
from src.documents.api_budget import ApiBudget, DEFAULT as BUDGET_DEFAULT
from src.documents.evaluation_runner import EvaluationStore
from src.documents.job_recovery import worker_lock, recover_stopped_jobs
from src.documents.limit_overrides import LimitOverrides
from src.documents.research_metrics import ResearchMetrics, utc_now
from src.b1_answering.providers.key_store import KeyStore
from src.api.routers import admin_ingestion as api
from src.auth.authorization import Principal


pytestmark = pytest.mark.skipif(
    os.environ.get('ADMIN_STATE_BACKEND') != 'postgres' or not os.environ.get('ADMIN_STATE_DATABASE_URL'),
    reason='requires isolated PostgreSQL admin-state database')


def test_admin_state_round_trip():
    root = Path('outputs/admin-ingestion')
    first, second = Queue(root), Queue(root)
    with first.connect() as conn:
        conn.execute("UPDATE jobs SET status='FAILED' WHERE status IN ('QUEUED','RUNNING')")
    ident, created = first.create_job('CRAWL', 'integration')
    assert created
    with pytest.raises(ValueError, match='ANOTHER_JOB_IS_RUNNING'):
        second.create_job('CRAWL', 'other-backend')
    with worker_lock(first, ident) as acquired:
        assert acquired
        with worker_lock(second, ident) as acquired_again:
            assert not acquired_again
    first.update_job(ident, 'RUNNING')
    payload = {'source': 'fireant', 'url': f'https://fireant.vn/bai-viet/test/{ident}',
               'title': 'Bài kiểm thử tích hợp', 'content': 'Nội dung kiểm thử. ' * 70,
               'published_at': utc_now(), 'symbols': ['FPT']}
    article_id, inserted = first.save_article(ident, payload)
    assert inserted and second.article(article_id)['status'] == 'PENDING'
    first.review(article_id, 'REJECTED', 'Kiểm tra bản nháp thử nghiệm.', 'integration')
    assert second.article(article_id)['status'] == 'REJECTED'
    assert first.audit_page()['total'] >= 1
    assert isinstance(first.published_article_refs(), list)
    assert first.overview('default-corpus')['job_counts']['RUNNING'] >= 1
    first.update_job(ident, 'FAILED')
    orphan, _ = first.create_job('CRAWL', 'integration-recovery')
    recovered = recover_stopped_jobs(second, at=datetime.now(timezone.utc) + timedelta(minutes=1))
    assert orphan in recovered and first.get_job(orphan)['status'] == 'FAILED'

    metrics = ResearchMetrics(root)
    trace = str(uuid.uuid4())
    metrics.record(trace, utc_now(), 21,
                   {'status': 'DRAFT_READY', 'scope': {'companies': ['FPT']},
                    'answering': {'status': 'DRAFT_READY', 'manifest': {'response_mode': 'ANSWER'}}},
                   [{'model': 'gemini-test', 'usage': {'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 15}}],
                   question='FPT?')
    assert metrics.detail(trace)['companies'] == ['FPT']
    assert any(row['id'] == trace for row in metrics.list(company='FPT')['items'])
    assert metrics.summary()['total'] >= 1

    budget = ApiBudget(root)
    version = budget.save(BUDGET_DEFAULT, 'integration', 'initial test', budget.configuration()['version'])
    assert budget.configuration()['version'] == version
    limits = LimitOverrides(root)
    current, _ = limits.current()
    newer = limits.save({'max_output_tokens': 1024}, 'integration', 'initial test', current)
    assert limits.current()[0] == newer

    evaluation = EvaluationStore(root)
    run_id = evaluation.create('integration', 1)
    with pytest.raises(ValueError, match='EVALUATION_ALREADY_RUNNING'):
        EvaluationStore(root).create('other-backend', 1)
    evaluation.add_result(run_id, 0, 'q1', {'score': 1})
    evaluation.update(run_id, done=1, summary={'total': 1}, status='DONE')
    assert evaluation.get(run_id)['results'][0]['score'] == 1

    keys = KeyStore(root, 'local-integration-secret-1234567890')
    item = keys.add('integration', 'AIza' + 'A' * 35, 'integration')
    assert keys.secret(item['id']) == 'AIza' + 'A' * 35
    assert keys.set_enabled(item['id'], False)['enabled'] is False
    keys.delete(item['id'])


def test_admin_api_reads_postgres_state():
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        assert client.get('/api/v1/admin/ingestion/source').status_code == 401
        app.dependency_overrides[api.access] = lambda: Principal(uuid.UUID(int=1), frozenset({'ADMINISTRATOR'}))
        assert client.get('/api/v1/admin/ingestion/source').status_code == 200
        assert client.get('/api/v1/admin/ingestion/audit').status_code == 200
        assert client.get('/api/v1/admin/ingestion/articles').status_code == 200
        assert client.get('/api/v1/admin/ingestion/traces').status_code == 200
        assert client.get('/api/v1/admin/ingestion/budget').status_code == 200
        assert client.get('/api/v1/admin/ingestion/limits').status_code == 200
