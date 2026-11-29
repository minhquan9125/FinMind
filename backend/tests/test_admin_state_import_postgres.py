"""Opt-in importer test with non-empty SQLite sources and a disposable PG target."""
import asyncio
import os
import tempfile
import uuid
from pathlib import Path

import asyncpg
import pytest

from scripts.import_admin_state import TABLES, import_rows
from src.b1_answering.providers.key_store import KeyStore
from src.documents.admin_ingestion import Queue
from src.documents.api_budget import ApiBudget, DEFAULT as BUDGET_DEFAULT
from src.documents.evaluation_runner import EvaluationStore
from src.documents.limit_overrides import LimitOverrides
from src.documents.research_metrics import ResearchMetrics, utc_now


pytestmark = pytest.mark.skipif(
    os.environ.get('ADMIN_STATE_BACKEND') != 'sqlite' or not os.environ.get('ADMIN_STATE_DATABASE_URL'),
    reason='requires SQLite source mode and empty isolated PostgreSQL target')


def test_import_all_tables_and_preserve_identity_sequences():
    with tempfile.TemporaryDirectory(dir='outputs') as folder:
        root = Path(folder)
        queue = Queue(root)
        job, _ = queue.create_job('CRAWL', 'import-test')
        queue.update_job(job, 'RUNNING')
        article, _ = queue.save_article(job, {'source': 'fireant',
            'url': 'https://fireant.vn/bai-viet/import/123', 'title': 'Bài nhập thử',
            'content': 'Nội dung kiểm tra.', 'published_at': utc_now(), 'symbols': ['FPT']})
        queue.review(article, 'REJECTED', 'Kiểm tra nhập liệu.', 'import-test')
        queue.update_job(job, 'FAILED')
        queue.audit('import-test', 'TEST', article)

        metrics = ResearchMetrics(root)
        metrics.record(str(uuid.uuid4()), utc_now(), 12,
                       {'status': 'DRAFT_READY', 'scope': {'companies': ['FPT']},
                        'answering': {'status': 'DRAFT_READY'}}, [], question='FPT?')
        budget = ApiBudget(root)
        budget.save(BUDGET_DEFAULT, 'import-test', 'test version', None)
        limits = LimitOverrides(root)
        limits.save({'max_output_tokens': 1024}, 'import-test', 'test version', None)
        evaluation = EvaluationStore(root)
        run = evaluation.create('import-test', 1)
        evaluation.add_result(run, 0, 'q1', {'score': 1})
        evaluation.update(run, done=1, status='DONE')
        keys = KeyStore(root, 'local-integration-secret-1234567890')
        keys.add('import', 'AIza' + 'B' * 35, 'import-test')
        keys.set_env_enabled('test-env-fingerprint', False, 'import-test')

        url = os.environ['ADMIN_STATE_DATABASE_URL']
        asyncio.run(import_rows(root, url, True))

        async def verify():
            conn = await asyncpg.connect(url)
            try:
                for schema, table, _, _ in TABLES:
                    assert await conn.fetchval(f'SELECT count(*) FROM {schema}.{table}') == 1
                before = await conn.fetchval('SELECT max(id) FROM admin_ops.audit')
                inserted = await conn.fetchval(
                    "INSERT INTO admin_ops.audit(actor,action,resource,at) VALUES('test','TEST','test',now()) RETURNING id")
                assert inserted > before
                before = await conn.fetchval('SELECT max(version_seq) FROM research_metrics.budget_versions')
                inserted = await conn.fetchval("""INSERT INTO research_metrics.budget_versions
                    (id,created_at,actor,reason,config) VALUES('extra',now(),'test','test','{}') RETURNING version_seq""")
                assert inserted > before
            finally:
                await conn.close()

        asyncio.run(verify())
