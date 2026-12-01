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
    from src.documents import admin_state
    admin_state._known.clear()  # each test starts from a new schema
    with psycopg.connect(DSN) as c:
        c.execute('DROP SCHEMA IF EXISTS admin_ops CASCADE; DROP SCHEMA IF EXISTS research_metrics CASCADE')
        c.execute('CREATE TABLE IF NOT EXISTS public.corpus_versions(corpus_version_id uuid PRIMARY KEY)')
        c.execute('CREATE TABLE IF NOT EXISTS public.index_versions(index_version_id uuid PRIMARY KEY)')
        c.execute('CREATE TABLE IF NOT EXISTS public.users(user_id uuid PRIMARY KEY,full_name text,email text,is_active boolean DEFAULT true,created_at timestamptz DEFAULT now(),updated_at timestamptz DEFAULT now(),last_login_at timestamptz,password_hash text)')
        c.execute('ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_login_at timestamptz')
        c.execute('CREATE SCHEMA IF NOT EXISTS research_chat')
        c.execute('CREATE TABLE IF NOT EXISTS research_chat.conversations(conversation_id uuid,user_id uuid REFERENCES public.users ON DELETE CASCADE,PRIMARY KEY(conversation_id,user_id))')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS test_conversation_id_unique ON research_chat.conversations(conversation_id)')
        c.execute('TRUNCATE public.users CASCADE')
        c.execute((Path(__file__).resolve().parents[2]/'docker/postgres/migrations/20261129_shared_admin_state.sql').read_text('utf-8'))
        c.execute((Path(__file__).resolve().parents[2]/'docker/postgres/migrations/20261129_admin_user_links.sql').read_text('utf-8'))
        c.execute((Path(__file__).resolve().parents[2]/'docker/postgres/migrations/20261129_admin_user_access.sql').read_text('utf-8'))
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


@pytest.mark.parametrize('version_order', ['_ordinal', 'version_seq'])
def test_admin_api_saves_and_reloads_from_another_backend(tmp_path, monkeypatch, version_order):
    """Exercise the browser's HTTP contract against real PostgreSQL storage."""
    from uuid import UUID
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routers import admin_ingestion as api
    from src.auth.authorization import Principal
    from src.core.config import get_settings
    from src.documents.admin_ingestion import Queue, crawl_job
    from src.documents.api_budget import DEFAULT

    if version_order == 'version_seq':
        import psycopg
        with psycopg.connect(DSN) as c:
            for table in ('budget_versions', 'limit_versions'):
                c.execute(f'ALTER TABLE research_metrics.{table} RENAME COLUMN _ordinal TO version_seq')
    settings = get_settings()
    base = '/api/v1/admin/ingestion'
    actor = str(UUID(int=1))

    def backend(root):
        monkeypatch.setattr(api, 'get_settings', lambda: settings.model_copy(
            update={'admin_ingestion_directory': root}))
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[api.access] = lambda: Principal(
            UUID(actor), frozenset({'ADMINISTRATOR'}))
        return TestClient(app)

    with backend(tmp_path/'first') as client:
        source = client.get(base+'/source').json()
        source.update(limit=23, symbols=['FPT'], enabled=False)
        assert client.put(base+'/source', json=source).status_code == 200
        budget = client.put(base+'/budget', json={**DEFAULT, 'mode':'free',
            'reason':'PostgreSQL API round trip', 'expected_version':None})
        assert budget.status_code == 200
        version = budget.json()['version']
        limits = client.put(base+'/limits', json={'values':{'max_generation_calls':3},
            'reason':'PostgreSQL API round trip', 'expected_version':None})
        assert limits.status_code == 200
        q = Queue(tmp_path/'first')
        job, _ = q.create_job('CRAWL', actor)
        crawl_job(q, job, lambda _: ([article()], []))
        aid = q.articles()[0]['id']
        response = client.post(base+f'/articles/{aid}/review', json={
            'decision':'APPROVED', 'note':'Kiểm tra lưu PostgreSQL qua API'})
        assert response.status_code == 200

    # A fresh API instance and a different local directory must see the same data.
    with backend(tmp_path/'second') as client:
        assert client.get(base+'/source').json()['limit'] == 23
        saved = client.get(base+'/budget').json()
        assert saved['version'] == version and saved['config']['mode'] == 'free'
        assert client.get(base+'/limits').json()['effective']['max_generation_calls'] == 3
        record = client.get(base+f'/articles/{aid}').json()
        assert record['status'] == 'APPROVED'
        assert record['reviews'][0]['actor'] == actor
        assert client.get(base+'/articles/selection').json()['approved_ids'] == [aid]
        assert client.put(base+'/budget', json={**DEFAULT, 'reason':'Stale version',
            'expected_version':None}).status_code == 409
        events = client.get(base+'/audit?category=operation').json()['items']
        assert {'SOURCE_CONFIG','BUDGET_CONFIG','LIMITS_CONFIG'} <= {e['action'] for e in events}
        reviews = client.get(base+'/audit?category=review').json()
        assert reviews['total'] == 1
        assert client.delete(base+f'/articles/{aid}').json()['deleted'] == [aid]
        assert client.get(base+'/articles').json()['total'] == 0
    assert not list(tmp_path.rglob('*.sqlite'))


def test_postgres_ocr_revision_retains_parent_and_review_history(tmp_path):
    from src.documents.admin_ingestion import Queue, crawl_job
    q = Queue(tmp_path/'first')
    job, _ = q.create_job('CRAWL', 'test')
    crawl_job(q, job, lambda _: ([article()], []))
    parent = q.articles()[0]['id']
    ocr, _ = q.create_job('OCR', 'test', article_ids=[parent])
    q.update_job(ocr, 'RUNNING')
    revision = {**article(), 'content':'Văn bản OCR cần kiểm tra lại',
                'extraction':{'parent_article_id':parent, 'requires_review':True}}
    child = q.save_ocr_revision(ocr, parent, revision, 'test')
    other = Queue(tmp_path/'second')
    old = other.article(parent)
    assert old['status'] == 'SUPERSEDED' and old['replacement_article_id'] == child
    assert old['reviews'][-1]['decision'] == 'SUPERSEDED'
    assert other.article(child)['payload']['content'] == revision['content']
    assert other.article(child)['status'] == 'PENDING'


def test_postgres_published_admin_news_reaches_user_feed(tmp_path):
    from src.documents.admin_ingestion import Queue
    from src.market_data.admin_news import published_admin_news
    q = Queue(tmp_path)
    job, _ = q.create_job('CRAWL', 'test')
    q.update_job(job, 'RUNNING')
    dates = ['2026-11-29T07:30:00+07:00', '2026-11-29T01:00:00Z', 'invalid-date']
    ids = []
    for i, published in enumerate(dates):
        aid, _ = q.save_article(job, {**article(), 'url':f'https://fireant.vn/bai-viet/test/{i}',
            'published_at':published, 'title':f'Published article {i}'})
        with q.connect() as c:
            c.execute("UPDATE articles SET status='INDEXED' WHERE id=?", (aid,))
        ids.append(aid)
    q.save_article(job, {**article(), 'title':'Pending article must remain private'})
    items = published_admin_news(tmp_path, 10)
    assert [item['id'] for item in items] == [ids[1],ids[0],ids[2]]
    assert all(item['origin'] == 'admin_indexed' for item in items)
    assert all('reviews' not in item and 'raw' not in item for item in items)


def test_trace_identity_foreign_keys_filters_and_actor_links(tmp_path):
    from uuid import uuid4
    import psycopg
    from src.documents.research_metrics import ResearchMetrics
    from src.documents.admin_ingestion import Queue
    owner,other,conversation=uuid4(),uuid4(),uuid4()
    with psycopg.connect(DSN) as c:
        c.execute('INSERT INTO public.users(user_id,full_name,email) VALUES(%s,%s,%s)',(owner,'Test owner','owner@example.invalid'))
        c.execute('INSERT INTO public.users(user_id) VALUES(%s)',(other,))
        c.execute('INSERT INTO research_chat.conversations VALUES(%s,%s)',(conversation,owner))
    metrics=ResearchMetrics(tmp_path)
    metrics.record('linked',datetime.now(timezone.utc).isoformat(),1,{},[],user_id=str(owner),conversation_id=str(conversation))
    row=metrics.list(user_id=owner,conversation_id=conversation)['items'][0]
    assert row['user_id']==str(owner) and row['user_name']=='Test owner'
    assert metrics.list(user_id=other)['total']==0
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        metrics.record('forged',datetime.now(timezone.utc).isoformat(),1,{},[],user_id=str(other),conversation_id=str(conversation))
    q=Queue(tmp_path);q.audit(str(owner),'TEST','record','A reason')
    event=q.audit_page()['items'][0]
    assert event['actor_user_id']==str(owner) and event['actor_name']=='Test owner' and event['note']=='A reason'
    q.audit('scheduler','TEST','system')
    assert q.audit_page()['items'][0]['actor_user_id'] is None
    with psycopg.connect(DSN) as c:c.execute('DELETE FROM public.users WHERE user_id=%s',(owner,))
    old=metrics.detail('linked')
    assert old['user_id'] is None and old['conversation_id'] is None


def test_user_access_updates_are_versioned_and_keep_last_admin():
    import asyncio
    from uuid import uuid4
    import asyncpg
    import psycopg
    from src.auth import admin_users
    a,b,member=uuid4(),uuid4(),uuid4()
    with psycopg.connect(DSN) as c:
        c.execute('CREATE TABLE IF NOT EXISTS public.roles(role_id uuid PRIMARY KEY,role_code text UNIQUE,description text)')
        c.execute('CREATE TABLE IF NOT EXISTS public.user_roles(user_id uuid REFERENCES public.users ON DELETE CASCADE,role_id uuid REFERENCES public.roles,PRIMARY KEY(user_id,role_id))')
        c.execute('CREATE TABLE IF NOT EXISTS public.sessions(session_id uuid PRIMARY KEY,user_id uuid REFERENCES public.users ON DELETE CASCADE,revoked_at timestamptz)')
        for role in ('ADMINISTRATOR','RESEARCHER'):
            c.execute('INSERT INTO public.roles VALUES(%s,%s,%s) ON CONFLICT(role_code) DO NOTHING',(uuid4(),role,role))
        for user,role in ((a,'ADMINISTRATOR'),(b,'ADMINISTRATOR'),(member,'RESEARCHER')):
            c.execute('INSERT INTO public.users(user_id,email,full_name) VALUES(%s,%s,%s)',(user,str(user)+'@example.invalid','A test account'))
            c.execute('INSERT INTO public.user_roles SELECT %s,role_id FROM public.roles WHERE role_code=%s',(user,role))
        c.execute('INSERT INTO public.sessions VALUES(%s,%s,NULL)',(uuid4(),member))
    async def run():
        pool=await asyncpg.create_pool(DSN,min_size=1,max_size=2)
        try:
            before=await admin_users.get_user(pool,member)
            changed=await admin_users.update_access(pool,member,a,is_active=False,roles=['RESEARCHER'],expected_updated_at=before['updated_at'],reason='Suspend a test account')
            assert changed['is_active'] is False
            async with pool.acquire() as c:
                assert await c.fetchval('SELECT revoked_at IS NOT NULL FROM public.sessions WHERE user_id=$1',member)
                assert await c.fetchval("SELECT actor_user_id FROM admin_ops.audit WHERE action='USER_ACCESS_UPDATE'")==a
            with pytest.raises(admin_users.UserAccessError,match='CHANGED'):
                await admin_users.update_access(pool,member,a,is_active=True,roles=['RESEARCHER'],expected_updated_at=before['updated_at'],reason='Stale change')
            simultaneous=await asyncio.gather(*(
                admin_users.update_access(pool,member,a,is_active=True,roles=['RESEARCHER'],
                    expected_updated_at=changed['updated_at'],reason='Concurrent change '+str(i))
                for i in range(2)),return_exceptions=True)
            assert sum(isinstance(r,dict) for r in simultaneous)==1
            assert sum(isinstance(r,admin_users.UserAccessError) and str(r)=='USER_ACCESS_CHANGED' for r in simultaneous)==1
            own=await admin_users.get_user(pool,a)
            with pytest.raises(admin_users.UserAccessError,match='OWN_ADMIN'):
                await admin_users.update_access(pool,a,a,is_active=False,roles=['RESEARCHER'],expected_updated_at=own['updated_at'],reason='Cannot lock myself')
            second=await admin_users.get_user(pool,b)
            await admin_users.update_access(pool,b,a,is_active=True,roles=['RESEARCHER'],expected_updated_at=second['updated_at'],reason='Remove one administrator')
            with pytest.raises(admin_users.UserAccessError,match='ACTOR_NOT_ADMINISTRATOR|LAST_ACTIVE_ADMIN'):
                await admin_users.update_access(pool,a,b,is_active=False,roles=['RESEARCHER'],expected_updated_at=own['updated_at'],reason='Cannot remove last admin')
            listed=await admin_users.list_users(pool,search='example.invalid')
            assert listed['total']==3 and all('password_hash' not in r for r in listed['items'])
        finally:await pool.close()
    asyncio.run(run())


def test_bootstrap_adoption_never_erases_existing_admin_work(tmp_path):
    import psycopg
    from scripts.migrate_admin_state import adopt_empty_bootstrap
    from src.documents.admin_ingestion import Queue
    q=Queue(tmp_path)
    q.audit('test','KEEP','record')
    with pytest.raises(RuntimeError,match='Existing admin state'):
        with psycopg.connect(DSN) as c:adopt_empty_bootstrap(c)
    assert q.audit_page()['total']==1


def test_bootstrap_adoption_preserves_a_manually_edited_source_config(tmp_path):
    import psycopg
    from scripts.migrate_admin_state import adopt_empty_bootstrap
    from src.documents.admin_ingestion import Queue
    q=Queue(tmp_path);q.config({**q.config(),'limit':19})
    with pytest.raises(RuntimeError,match='not a bootstrap default'):
        with psycopg.connect(DSN) as c:adopt_empty_bootstrap(c)
    assert q.config()['limit']==19
