"""Migration + runtime-role integration on the isolated PostgreSQL cluster."""
import json
import os
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
from pydantic import SecretStr
import asyncpg
import pytest
import pytest_asyncio
from src.market_data.db_news import _SQL

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT/'PostgreSQL/migrations'
INDEX = MIGRATIONS/'20261127000100_news_document_lookup.sql'
ACCESS = MIGRATIONS/'20261127000200_market_reader_access.sql'


@pytest_asyncio.fixture
async def database():
    try:
        admin = await asyncpg.connect('postgresql://finmind_test@127.0.0.1:15434/postgres', timeout=3)
    except (OSError, TimeoutError):
        pytest.skip('Isolated PostgreSQL test cluster is not running on 15434')
    name = 'market_read_test_' + uuid4().hex
    conn = None
    try:
        await admin.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finmind_app_runtime') THEN CREATE ROLE finmind_app_runtime NOLOGIN NOBYPASSRLS; END IF; END $$")
        await admin.execute(f'CREATE DATABASE {name}')
        conn = await asyncpg.connect(f'postgresql://finmind_test@127.0.0.1:15434/{name}')
        await conn.execute((ROOT/'docker/postgres/init/010_schema.sql').read_text(encoding='utf-8'))
        await conn.execute((MIGRATIONS/'20261111000100_daily_market_activity.sql').read_text(encoding='utf-8'))
        yield conn
    finally:
        if conn: await conn.close()
        await admin.execute(f'DROP DATABASE IF EXISTS {name}')
        await admin.close()


@pytest.mark.asyncio
async def test_market_grants_work_with_rls_without_exposing_operator_columns(database):
    conn = database
    assert not await conn.fetchval("SELECT has_table_privilege('finmind_app_runtime','public.daily_market_activity','SELECT')")
    source = uuid4()
    await conn.execute("INSERT INTO sources(source_id,name,approval_status,scope_note) VALUES($1,'fixture','APPROVED','operator note')", source)
    for _ in range(2): await conn.execute(ACCESS.read_text(encoding='utf-8'))
    async with conn.transaction():
        await conn.execute('SET LOCAL ROLE finmind_app_runtime')
        assert await conn.fetchval('SELECT name FROM sources WHERE source_id=$1', source) == 'fixture'
        assert await conn.fetchval('SELECT count(*) FROM daily_market_activity') == 0
        assert await conn.fetchval("SELECT has_table_privilege(current_user,'public.daily_market_activity','INSERT')") is False
        assert await conn.fetchval("SELECT has_column_privilege(current_user,'public.sources','scope_note','SELECT')") is False
        assert await conn.fetchval("SELECT has_column_privilege(current_user,'public.raw_payloads','payload','SELECT')") is False
        assert await conn.fetchval("SELECT relrowsecurity FROM pg_class WHERE oid='public.daily_market_activity'::regclass")


@pytest.mark.asyncio
async def test_news_lookup_preserves_document_dates_and_ignores_superseded_chunks(database):
    conn = database
    for _ in range(2): await conn.execute(INDEX.read_text(encoding='utf-8'))
    index = uuid4()
    await conn.execute('INSERT INTO index_versions(index_version_id) VALUES($1)', index)
    docs = [uuid4() for _ in range(3)]
    for doc, title, published in zip(docs, ['fallback','document date','no date'], [None,'2026-11-27T00:00:00+00:00',None]):
        await conn.execute("INSERT INTO documents(document_id,doc_type,title,published_at) VALUES($1,'NEWS',$2,$3::text::timestamptz)",doc,title,published)
    vector = '['+','.join(['0']*1024)+']'
    for number, (stamp, superseded) in enumerate([('2026-12-01',True),('2026-11-26',False)]):
        await conn.execute('''INSERT INTO text_chunks(chunk_id,document_id,index_version_id,chunk_index,embedding,locator_json,superseded_at)
            VALUES($1,$2,$3,$4,$5::vector,$6::jsonb,CASE WHEN $7 THEN now() ELSE NULL END)''',
            uuid4(),docs[0],index,number,vector,json.dumps({'published_at':stamp}),superseded)
    rows = await conn.fetch(_SQL,3)
    assert [r['id'] for r in rows] == [str(docs[1]),str(docs[0]),str(docs[2])]
    assert [r['published_at'] for r in rows] == ['2026-11-27','2026-11-26',None]
    await conn.execute('SET enable_seqscan=off')
    plan = await conn.fetchval('EXPLAIN (FORMAT JSON) '+_SQL,3)
    assert 'idx_text_chunks_document_current' in plan


@pytest.mark.asyncio
async def test_new_article_reaches_frozen_corpus_and_chat_with_verified_source(database, tmp_path):
    """Real SQL/source replay; opt in to cached BGE with RUN_REAL_EMBEDDING_PIPELINE=1."""
    from src.documents.admin_ingestion import Queue, crawl_job
    from src.documents.admin_news_index import build, activate
    from src.retrieval_orchestration.live_research import DenseEvidenceRetriever, LiveResearchService, MODEL
    from src.core.db import _init_connection
    conn=database
    database_name=await conn.fetchval('SELECT current_database()')
    dsn=f'postgresql://finmind_test@127.0.0.1:15434/{database_name}'
    queue=Queue(tmp_path/'isolated-queue')
    crawl,_=queue.create_job('CRAWL','fixture-reviewer')
    article=dict(source='fireant',url='https://fireant.vn/bai-viet/fixture/123',
        title='FPT công bố trung tâm dữ liệu mới',symbols=['FPT'],
        published_at='2026-11-26T07:00:00+07:00',
        content='FPT công bố trung tâm dữ liệu mới tại Việt Nam. Đây là tài liệu fixture kiểm tra pipeline, không phải tin thật.',
        raw={'fixture':True})
    crawl_job(queue,crawl,lambda limit:([article],[]))
    aid=queue.articles()[0]['id']
    queue.review(aid,'APPROVED','Nguồn fixture được kiểm tra trong DB cô lập.','fixture-reviewer')
    job,_=queue.create_job('INDEX','fixture-reviewer',article_ids=[aid])
    settings=SimpleNamespace(admin_ingest_database_url=SecretStr(dsn),
        embedding_model_ref=MODEL,research_corpus_version_id=None)
    class Embedder:
        model_name='BAAI/bge-m3'
        revision='5617a9f61b028005a4858fdac845db406aefb181'
        def embed_texts(self,texts): return [[1.0]+[0.0]*1023 for _ in texts]
        def embed_query(self,text): return [1.0]+[0.0]*1023
    embedder=Embedder()
    if os.getenv('RUN_REAL_EMBEDDING_PIPELINE')=='1':
        from src.documents.embeddings import EmbeddingService
        embedder=EmbeddingService(Embedder.model_name,revision=Embedder.revision,device='cpu',batch_size=1)
    await build(queue,job,settings,embedder)
    assert queue.get_job(job)['status']=='INDEXED'
    await activate(queue,job,settings)
    assert queue.get_job(job)['status']=='ACTIVE'
    cid=queue.get_job(job)['details']['corpus_version_id']
    assert await conn.fetchval('SELECT status FROM corpus_versions WHERE corpus_version_id=$1::uuid',cid)=='FROZEN'
    pool=await asyncpg.create_pool(dsn,min_size=1,max_size=1,init=_init_connection)
    try:
        retriever=DenseEvidenceRetriever(pool,embedder,corpus_version_id=cid,backend='dense',cache_dir=tmp_path/'cache')
        pack=await retriever.retrieve('FPT công bố trung tâm dữ liệu',dict(source_type='NEWS',companies=['FPT'],
            periods=['LATEST_AVAILABLE_PERIOD'],reporting_entity='UNKNOWN',metric_code=None))
        assert pack['items'] and pack['corpus_version_id']==cid
        result=await LiveResearchService(retriever).answer('Tin tức FPT mới nhất','isolated-pipeline')
        assert result['reason_code']=='STORED_NEWS_READY'
        assert result['answering']['status']=='DRAFT_READY'
        assert result['evidence_pack']['corpus_version_id']==cid
        assert result['answering']['citations']
        assert 'trung tâm dữ liệu' in result['answering']['draft']
        assert all(item['source_verified'] for item in result['evidence_pack']['items'])
    finally:
        await pool.close()
