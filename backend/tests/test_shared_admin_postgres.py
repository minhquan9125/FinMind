"""Real PostgreSQL contract/concurrency tests; never use application credentials."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Event

import pytest

DSN = os.environ.get('FINMIND_ADMIN_TEST_DSN')
pytestmark = pytest.mark.skipif(not DSN, reason='Dedicated PostgreSQL test DSN required')


@pytest.fixture(autouse=True)
def postgres(monkeypatch):
    if not DSN: yield; return
    from urllib.parse import urlsplit
    target = urlsplit(DSN)
    assert target.hostname in ('127.0.0.1','localhost') and target.path.startswith('/finmind_admin_tests_')
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute('DROP SCHEMA IF EXISTS admin_ops CASCADE; DROP SCHEMA IF EXISTS research_metrics CASCADE')
        c.execute('CREATE TABLE IF NOT EXISTS public.corpus_versions(corpus_version_id uuid PRIMARY KEY)')
        c.execute('CREATE TABLE IF NOT EXISTS public.index_versions(index_version_id uuid PRIMARY KEY)')
        c.execute((Path(__file__).resolve().parents[2]/'docker/postgres/migrations/20261129_shared_admin_state.sql').read_text('utf-8'))
        c.execute('DELETE FROM public.admin_serving_corpus')
    monkeypatch.setenv('ADMIN_STATE_BACKEND','postgres')
    monkeypatch.setenv('ADMIN_STATE_DATABASE_URL',DSN)
    from src.core.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def article():
    return dict(source='fireant',url='https://fireant.vn/source',title='FPT',content='Nội dung đã kiểm tra',symbols=['FPT'])


def test_two_machines_share_queue_reviews_and_schedule(tmp_path):
    from src.documents.admin_ingestion import Queue,crawl_job
    a,b=Queue(tmp_path/'a'),Queue(tmp_path/'b')
    a.config({'enabled':True,'hour':7,'limit':20})
    assert b.config()['limit']==20
    day=datetime(2026,11,29,tzinfo=timezone.utc)
    ident=a.due(day)
    assert ident and b.due(day) is None
    crawl_job(a,ident,lambda _:([article()],[]))
    aid=b.articles()[0]['id']
    b.review(aid,'APPROVED','Kiểm tra nguồn','reviewer')
    assert a.article(aid)['status']=='APPROVED'
    assert a.article(aid)['reviews'][0]['actor']=='reviewer'
    assert b.audit_page()['total']>=1
    assert not list(tmp_path.rglob('*.sqlite'))
    assert len(a.published_article_refs())==0
    index,_=a.create_job('INDEX','operator',article_ids=[aid])
    a.update_job(index,'INDEXED')
    a.finish_index(index,{'phase':'TEST'})
    assert b.published_article_refs()[0]['symbols']==['FPT']


def test_only_one_concurrent_job_is_created(tmp_path):
    from src.documents.admin_ingestion import Queue
    a,b=Queue(tmp_path/'a'),Queue(tmp_path/'b')
    def create(q):
        try: return q.create_job('CRAWL','system:test')[0]
        except ValueError as exc: return str(exc)
    with ThreadPoolExecutor(2) as pool: results=list(pool.map(create,[a,b]))
    assert results.count('ANOTHER_JOB_IS_RUNNING')==1
    assert len(a.jobs())==1


def test_worker_and_recovery_locks_are_shared_across_roots(tmp_path):
    from src.documents.admin_ingestion import Queue
    from src.documents.job_recovery import worker_lock,recover_stopped_jobs
    a,b=Queue(tmp_path/'a'),Queue(tmp_path/'b')
    ident,_=a.create_job('CRAWL','system:test')
    with worker_lock(a,ident) as first:
        assert first
        with worker_lock(b,ident) as second: assert not second
        assert recover_stopped_jobs(b,grace_seconds=-1)==[]
    assert recover_stopped_jobs(b,grace_seconds=-1)==[ident]
    assert a.get_job(ident)['status']=='FAILED'


def test_shared_trace_json_and_timezone_rollup(tmp_path):
    from src.documents.research_metrics import ResearchMetrics
    a,b=ResearchMetrics(tmp_path/'a'),ResearchMetrics(tmp_path/'b')
    at='2026-11-28T17:01:00+00:00'
    result={'scope':{'companies':['FPT']},'answering':{'status':'DRAFT_READY'}}
    calls=[{'model':'test','usage':{'input_tokens':10,'output_tokens':3,'total_tokens':15}}, {'model':'test','usage':None}]
    a.record('test',at,40,result,calls,question='Câu hỏi')
    b.record('test',at,40,result,calls)
    data=b.summary(datetime(2026,11,29,tzinfo=timezone.utc))
    assert data['total']==1 and data['total_tokens']==15 and data['unknown_calls']==1
    assert data['models'][0]['input_tokens']==10
    assert b.list(company='FPT',day='2026-11-29')['total']==1
    assert b.detail('test')['details']['question']=='Câu hỏi'


def test_shared_configuration_conflict_and_key_encryption(tmp_path):
    from src.documents.api_budget import ApiBudget,DEFAULT
    from src.documents.limit_overrides import LimitOverrides
    from src.b1_answering.providers.key_store import KeyStore
    a,b=ApiBudget(tmp_path/'a'),ApiBudget(tmp_path/'b')
    v=a.save(DEFAULT,'admin','initial',None)
    with pytest.raises(ValueError,match='CHANGED'): b.save(DEFAULT,'admin','stale',None)
    b.save({**DEFAULT,'mode':'free'},'admin','new',v)
    assert a.configuration()['config']['mode']=='free'
    limits=LimitOverrides(tmp_path/'a');lv=limits.save({'max_output_tokens':1024},'admin','reason',None)
    assert LimitOverrides(tmp_path/'b').current()==(lv,{'max_output_tokens':1024})
    key='AIza'+'a'*35
    store=KeyStore(tmp_path/'a','test-only-encryption-secret-value')
    ident=store.add('test key',key,'admin',verified=True)['id']
    other=KeyStore(tmp_path/'b','test-only-encryption-secret-value')
    assert other.secret(ident)==key
    other.set_enabled(ident,False)
    assert store.active_keys()==([],[])
    other.set_env_enabled('test-digest',False,'admin')
    assert 'test-digest' in store.disabled_env()


def test_shared_evaluation_progress_and_exclusion(tmp_path):
    from src.documents.evaluation_runner import EvaluationStore
    a,b=EvaluationStore(tmp_path/'a'),EvaluationStore(tmp_path/'b')
    ident=a.create('admin',1)
    with pytest.raises(ValueError,match='ALREADY_RUNNING'): b.create('admin',1)
    b.add_result(ident,1,'q1',{'answer':'test'})
    b.update(ident,done=1,status='COMPLETED',summary={'total':1})
    assert a.get(ident)['results'][0]['answer']=='test'
    assert a.get(ident)['done']==1


def test_failed_transaction_rolls_back_all_writes(tmp_path):
    from src.documents.admin_ingestion import Queue
    q=Queue(tmp_path)
    with pytest.raises(RuntimeError):
        with q.connect() as c:
            c.execute('INSERT INTO audit(actor,action,resource,at) VALUES(?,?,?,?)',('test','TEST','test',datetime.now(timezone.utc).isoformat()))
            raise RuntimeError('rollback')
    assert q.audit_page()['total']==0


def test_import_retry_keeps_order_and_conflict_never_overwrites():
    import sqlite3
    import psycopg
    from scripts.migrate_admin_state import import_table
    source=sqlite3.connect(':memory:')
    source.execute('CREATE TABLE budget_versions(id TEXT PRIMARY KEY,created_at TEXT,actor TEXT,reason TEXT,config TEXT)')
    at='2026-11-29T00:00:00+00:00'
    source.execute('INSERT INTO budget_versions VALUES(?,?,?,?,?)',('z-first',at,'admin','first','{}'))
    source.execute('INSERT INTO budget_versions VALUES(?,?,?,?,?)',('a-second',at,'admin','second','{}'))
    with psycopg.connect(DSN) as c:
        assert import_table(c,source,'research_metrics','budget_versions')['inserted']==2
        assert import_table(c,source,'research_metrics','budget_versions')['inserted']==0
        assert c.execute('SELECT id FROM research_metrics.budget_versions ORDER BY _ordinal DESC LIMIT 1').fetchone()[0]=='a-second'
    source.execute("UPDATE budget_versions SET reason='changed' WHERE id='a-second'")
    with pytest.raises(RuntimeError,match='conflict'):
        with psycopg.connect(DSN) as c:import_table(c,source,'research_metrics','budget_versions')
    with psycopg.connect(DSN) as c:
        assert c.execute("SELECT reason FROM research_metrics.budget_versions WHERE id='a-second'").fetchone()[0]=='second'
    source.close()


def test_cleanup_inventory_detects_nonempty_and_external_dependencies():
    import psycopg
    from scripts.retire_legacy_admin_tables import inspect,TARGETS
    assert 'schema_migrations' not in TARGETS and 'ingestion_jobs' not in TARGETS
    with psycopg.connect(DSN) as c:
        c.execute('CREATE TABLE public.queries(id integer PRIMARY KEY)')
        c.execute('CREATE TABLE public.keep_external(id integer REFERENCES public.queries)')
        c.execute('INSERT INTO public.queries VALUES(1)')
        _,counts,external=inspect(c)
        assert counts['queries']==1 and external==[{'source':'keep_external','target':'queries'}]
        c.execute('DROP TABLE public.keep_external; DROP TABLE public.queries')


def test_corpus_pointer_uses_existing_public_table_and_ignores_stale_cache(tmp_path):
    import uuid
    import psycopg
    from src.documents.admin_ingestion import Queue
    from src.documents.shared_serving import shared_pointer
    corpus,index=str(uuid.uuid4()),str(uuid.uuid4())
    with psycopg.connect(DSN) as c:
        c.execute('INSERT INTO public.corpus_versions VALUES(%s)',(corpus,))
        c.execute('INSERT INTO public.index_versions VALUES(%s)',(index,))
    a,b=Queue(tmp_path/'a'),Queue(tmp_path/'b')
    shared_pointer().set('stale-cache','stale-index')
    a.publish_corpus(corpus,index)
    assert b.serving_corpus('default')==corpus
    assert b.overview('default')['corpus_id']==corpus
    with psycopg.connect(DSN) as c:
        assert c.execute("SELECT to_regclass('admin_ops.serving_corpus')").fetchone()[0] is None


def test_postgres_failure_never_opens_local_sqlite(tmp_path,monkeypatch):
    from src.core.config import get_settings
    from src.documents.admin_ingestion import Queue
    monkeypatch.setenv('ADMIN_STATE_DATABASE_URL','postgresql://unavailable@127.0.0.1:1/not_available')
    get_settings.cache_clear()
    # Avoid pool reconnection retries in this fail-closed contract test.
    from src.documents import admin_state
    def unavailable(_):raise RuntimeError('database unavailable')
    monkeypatch.setattr(admin_state,'connection_pool',unavailable)
    with pytest.raises(RuntimeError,match='unavailable'):Queue(tmp_path)
    assert not (tmp_path/'control.sqlite').exists()
