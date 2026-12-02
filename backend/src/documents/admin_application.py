"""Use cases for administering document ingestion and review."""
import asyncio
from pathlib import Path
import uuid

from .admin_ingestion import crawl_job
from .admin_news_index import activate, index_job


class AdminFailure(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _operation(fn):
    try:
        return fn()
    except ValueError as exc:
        raise AdminFailure(409, detail=str(exc)) from None


def create_crawl(q, actor, limit=None, symbol=None):
    ident, _ = _operation(lambda: q.create_job('CRAWL', str(actor)))
    if limit is not None or symbol is not None:
        scope={k:v for k,v in {'limit':limit,'symbols':[symbol] if symbol else None,
                              'include_market':False if symbol else None}.items() if v is not None}
        q.update_job(ident,'QUEUED',crawl_scope=scope)
    return ident


async def crawl(queue, schedule, actor, limit, symbol):
    q = queue(); ident = create_crawl(q,actor,limit,symbol)
    schedule(crawl_job, q, ident)
    return {'job_id': ident, 'status': 'QUEUED'}


async def pipeline(queue, schedule, actor, limit, symbol, get_settings):
    """Crawl now, then run the stages enabled in the source config (review, DB index, corpus switch)."""
    from .admin_pipeline import run_full
    settings = get_settings(); q = queue()
    if q.config()['auto_index'] and not settings.admin_ingest_database_url:
        raise AdminFailure(503, detail='ADMIN_INGEST_DATABASE_URL_REQUIRED')
    ident = create_crawl(q,actor,limit,symbol)
    schedule(run_full, q, ident, settings)
    return {'job_id': ident, 'status': 'QUEUED'}


async def recheck_review(queue, schedule, actor):
    from .admin_news_ocr import recheck_job
    q = queue()
    ident, _ = _operation(lambda: q.create_job('RECHECK', str(actor)))
    schedule(recheck_job, q, ident)
    return {'job_id': ident, 'status': 'QUEUED'}


async def article_chunks(queue, article_id, offset, limit):
    from ..core.db import get_pool
    from .admin_news_index import prepare
    from .repository import get_processed_article_chunks
    q = queue(); record = _operation(lambda: q.article(str(article_id)))
    versions = q.processed_jobs(str(article_id))
    if record['status'] != 'INDEXED' or not versions:
        raise AdminFailure(409, detail='ARTICLE_NOT_INDEXED')
    _, _, _, doc, _ = prepare({**record, 'status':'APPROVED'})
    version_ids = [uuid.UUID(j['id']) for j in versions]
    try:
        total, rebuilt = await get_processed_article_chunks(
            get_pool(), uuid.UUID(doc.document_id), version_ids, offset, limit
        )
        return {'article_id':str(article_id),'total':total,'offset':offset,'limit':limit,
                'versions':[{'index_version_id':j['id'],'status':j['status'],'corpus_version_id':j['details'].get('corpus_version_id')} for j in versions],
                'items':[{'chunk_id':r['chunk_id'],'index_version_id':r['index_version_id'],
                          'position':r['chunk_index'],'token_count':r['token_count'],
                          'content_hash':r['content_hash'].strip(),'text':r['text']} for r in rebuilt]}
    except Exception:
        raise AdminFailure(503, detail='PROCESSED_CHUNKS_UNAVAILABLE') from None


async def extract_source(queue, schedule, actor, article_id):
    from .admin_news_ocr import ocr_job
    q = queue()
    ident, _ = _operation(lambda: q.create_job('OCR', str(actor), article_ids=[str(article_id)]))
    schedule(ocr_job, q, ident)
    return {'job_id': ident, 'status': 'QUEUED'}


def review_article(queue, ident, decision, note, actor):
    q = queue(); q.review(ident, decision, note, actor)
    return q.article(ident)


async def index(queue, schedule, actor, article_ids, get_settings):
    settings = get_settings()
    if not settings.admin_ingest_database_url:
        raise AdminFailure(503, detail='ADMIN_INGEST_DATABASE_URL_REQUIRED')
    q = queue()
    ident, _ = _operation(lambda: q.create_job('INDEX', str(actor), article_ids=[str(i) for i in article_ids]))
    schedule(index_job, q, ident, settings)
    return {'job_id': ident, 'status': 'QUEUED'}


async def publish(queue, actor, job_id, get_settings):
    q = queue()
    try:
        await activate(q, str(job_id), get_settings())
        q.update_job(str(job_id), 'ACTIVE', activated_by=str(actor))
        return q.get_job(str(job_id))
    except ValueError as exc:
        raise AdminFailure(409, detail=str(exc)) from None
    except Exception:
        raise AdminFailure(503, detail='INDEX_ACTIVATION_UNAVAILABLE') from None


async def retry_index(queue, schedule, actor, job_id, get_settings):
    q=queue()
    ident=_operation(lambda: q.retry_index(str(job_id),str(actor)))
    schedule(index_job,q,ident,get_settings())
    return {'job_id':ident,'status':q.get_job(ident)['status']}


async def resume_job(queue, schedule, actor, job_id, get_settings):
    from .admin_news_ocr import ocr_job,recheck_job
    q=queue();ident=_operation(lambda:q.resume_job(str(job_id),str(actor)))
    kind=q.get_job(ident)['kind']
    if kind=='INDEX':schedule(index_job,q,ident,get_settings())
    else:schedule({'CRAWL':crawl_job,'OCR':ocr_job,'RECHECK':recheck_job}[kind],q,ident)
    return {'job_id':ident,'status':q.get_job(ident)['status']}


async def search(queue, job_id, question):
    from ..core.db import get_pool
    from .embeddings import get_embedding_service
    from ..vector_retrieval.backend import HybridRetriever
    q = queue(); job = _operation(lambda: q.get_job(str(job_id)))
    if job['status'] != 'ACTIVE': raise AdminFailure(409, detail='INDEX_NOT_ACTIVE')
    try:
        retriever = HybridRetriever(get_pool(), get_embedding_service(), corpus_version_id=job['details']['corpus_version_id'],max_cache_age=7*24*3600)
        path = (Path(__file__).resolve().parents[1]/'vector_retrieval'/'.cache'/
                ('corpus-'+job['details']['corpus_version_id']+'.json')) if job['details'].get('shared_base_corpus') else q.root / ('search-' + str(job_id) + '.json')
        await retriever.prepare_cache(str(job_id), path)
        result = await retriever.search(question, str(job_id), str(path), doc_type='NEWS', top_k=5)
        return {'corpus_version_id': job['details']['corpus_version_id'],
                'items': [{'chunk_id': r['chunk_id'], 'title': r['title'], 'text': r['text'],
                           'source_url': (r.get('locator') or {}).get('url'), 'content_hash': r['content_hash']}
                          for r in result.get('results', [])]}
    except Exception:
        raise AdminFailure(503, detail='NEW_CORPUS_SEARCH_UNAVAILABLE') from None


async def ingestion_overview(queue, settings, get_pool, initialization):
    from .research_metrics import ResearchMetrics
    from .api_budget import ApiBudget
    from .admin_corpus import read_storage_summary
    async def part(read):
        try: return await asyncio.to_thread(read)
        except Exception: return {'status': 'unavailable'}
    # Independent reads over a remote database: run them together.
    data, telemetry, api_budget = await asyncio.gather(
        asyncio.to_thread(lambda: queue().overview(settings.research_corpus_version_id)),
        part(lambda: ResearchMetrics(settings.admin_ingestion_directory).summary()),
        part(lambda: ApiBudget(settings.admin_ingestion_directory).snapshot()))
    data.update(telemetry=telemetry, api_budget=api_budget)
    data['initialization'] = initialization
    try:
        row = await asyncio.wait_for(
            read_storage_summary(get_pool(), uuid.UUID(data['corpus_id'])), timeout=5
        )
        data['storage'] = {'status': 'available' if row else 'missing', **(dict(row) if row else {})}
    except Exception:
        # Do not expose connection strings or provider errors to the browser.
        data['storage'] = {'status': 'unavailable'}
    return data


def list_audit_events(queue, offset, limit, category):
    return queue().audit_page(offset, limit, category)


def read_source_config(queue):
    return queue().config()


def configure_source(queue, config, actor):
    store = queue()
    saved = store.config(config)
    store.audit(actor, 'SOURCE_CONFIG', 'fireant')
    return saved


def serving_corpus_id(queue, default):
    return queue().serving_corpus(default)


def list_jobs(queue):
    return {'items': queue().jobs()}


def list_articles(queue, status, offset, limit):
    store = queue()
    return {
        'items': store.articles(status, offset, limit),
        'total': store.article_count(status),
        'offset': offset,
        'limit': limit,
    }


def interrupt_job(queue, job_id, actor):
    return queue().interrupt(job_id, actor)


def delete_articles(queue, actor, article_ids):
    return queue().delete_articles(actor, article_ids)


def auto_review_articles(queue, actor):
    return queue().auto_review(actor)


def article_selection(queue):
    return queue().selection()


def read_article(queue, article_id):
    return queue().article(article_id)


def audit_operator_action(queue, actor, action, resource):
    queue().audit(actor, action, resource)
