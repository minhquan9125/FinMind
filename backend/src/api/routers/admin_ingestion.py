"""Admin collection/review/index actions; each request rechecks server grants."""
import uuid
import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from ...documents.admin_ingestion import DEFAULT
from starlette.concurrency import run_in_threadpool

from ...auth.authorization import require_roles
from ...core.config import get_settings
from ...documents.admin_ingestion import Queue
from ...documents import admin_application as workflows

access = require_roles('ADMINISTRATOR')
router = APIRouter(prefix='/api/v1/admin/ingestion', tags=['admin-ingestion'], dependencies=[Depends(access)])


def queue():
    return Queue(get_settings().admin_ingestion_directory)


async def _execute_workflow(use_case, *args):
    try:
        return await use_case(*args)
    except workflows.AdminFailure as exc:
        raise HTTPException(exc.status_code, detail=exc.detail) from None


def operation(fn):
    try: return fn()
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from None


@router.get('/overview')
async def overview(request: Request):
    from ...core.db import get_pool
    settings = get_settings()
    from ...documents.research_metrics import ResearchMetrics
    from ...documents.api_budget import ApiBudget
    from ...documents.admin_corpus import read_storage_summary
    async def part(read):
        try: return await run_in_threadpool(read)
        except Exception: return {'status': 'unavailable'}
    # Independent reads over a remote database: run them together.
    data, telemetry, api_budget = await asyncio.gather(
        run_in_threadpool(lambda: queue().overview(settings.research_corpus_version_id)),
        part(lambda: ResearchMetrics(settings.admin_ingestion_directory).summary()),
        part(lambda: ApiBudget(settings.admin_ingestion_directory).snapshot()))
    data.update(telemetry=telemetry, api_budget=api_budget)
    # Warmup only proves local initialization, not the availability of the LLM provider.
    data['initialization'] = {
        key: getattr(request.app.state, key + '_warmup', {}).get('status', 'not_started')
        for key in ('research', 'router')
    }
    try:
        row = await asyncio.wait_for(
            read_storage_summary(get_pool(), uuid.UUID(data['corpus_id'])), timeout=5
        )
        data['storage'] = {'status': 'available' if row else 'missing', **(dict(row) if row else {})}
    except Exception:
        # Do not expose connection strings or provider errors to the browser.
        data['storage'] = {'status': 'unavailable'}
    return data


@router.get('/audit')
async def audit_events(offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                       category: Literal['operation', 'review'] | None = None):
    return await run_in_threadpool(lambda: queue().audit_page(offset, limit, category))


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['fireant'] = 'fireant'
    enabled: bool = False
    hour: int = Field(7, ge=0, le=23)
    limit: int = Field(100, ge=1, le=500)
    symbols: list[str] = Field(default_factory=lambda: list(DEFAULT['symbols']), max_length=30)
    max_pages: int = Field(5, ge=1, le=20)
    include_market: bool = True
    auto_approve: bool = False
    auto_index: bool = False
    auto_activate: bool = False

    @model_validator(mode='after')
    def activation_needs_index(self):
        if self.auto_activate and not self.auto_index:
            raise ValueError('auto_activate requires auto_index')
        return self

    @field_validator('symbols')
    @classmethod
    def tickers(cls, values):
        import re
        if any(not re.fullmatch('[A-Z]{3}', v) for v in values): raise ValueError('Ticker must have 3 uppercase letters')
        return list(dict.fromkeys(values))

    @model_validator(mode='after')
    def scope_required(self):
        if not self.symbols and not self.include_market: raise ValueError('Select tickers or market news')
        return self


class ModelRate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    model: str=Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.:/@-]+$')
    input_per_million: Decimal=Field(ge=0,le=1000000,max_digits=14,decimal_places=6,allow_inf_nan=False)
    output_per_million: Decimal=Field(ge=0,le=1000000,max_digits=14,decimal_places=6,allow_inf_nan=False)


class BudgetConfig(BaseModel):
    model_config=ConfigDict(extra='forbid')
    mode: Literal['unconfigured','free','paid']
    period: Literal['day','month']
    limit_usd: Decimal=Field(gt=0,le=1000000,max_digits=14,decimal_places=6,allow_inf_nan=False)
    warn_at: int=Field(ge=1,le=100)
    rates: list[ModelRate]=Field(default_factory=list,max_length=30)
    reason: str=Field(min_length=3,max_length=1000)
    expected_version: uuid.UUID | None=None

    @model_validator(mode='after')
    def valid_rates(self):
        if len({r.model for r in self.rates})!=len(self.rates):raise ValueError('Duplicate model')
        if self.mode=='paid' and not self.rates:raise ValueError('Paid mode requires prices')
        if len(self.reason.strip())<3:raise ValueError('Reason required')
        return self


@router.get('/budget')
async def budget():
    from ...documents.api_budget import ApiBudget
    return await run_in_threadpool(lambda:ApiBudget(get_settings().admin_ingestion_directory).snapshot())


@router.put('/budget')
async def configure_budget(payload: BudgetConfig,principal=Depends(access)):
    from ...documents.api_budget import ApiBudget
    def save():
        cfg=payload.model_dump(mode='json',exclude={'reason','expected_version'})
        store=ApiBudget(get_settings().admin_ingestion_directory)
        version=operation(lambda:store.save(cfg,str(principal.user_id),payload.reason.strip(),str(payload.expected_version) if payload.expected_version else None))
        queue().audit(str(principal.user_id),'BUDGET_CONFIG',version)
        return store.snapshot()
    return await run_in_threadpool(save)


@router.get('/traces')
async def traces(offset: int=Query(0,ge=0),limit: int=Query(30,ge=1,le=100),
    outcome: Literal['SUCCESS','ERROR','INSUFFICIENT_EVIDENCE','CLARIFICATION','OTHER'] | None=None,
    company: str | None=Query(None,pattern=r'^[A-Z0-9]{1,15}$'),day: date | None=None,
    user_id: uuid.UUID | None=None,conversation_id: uuid.UUID | None=None):
    from ...documents.research_metrics import ResearchMetrics
    return await run_in_threadpool(lambda:ResearchMetrics(get_settings().admin_ingestion_directory).list(
        offset,limit,outcome_filter=outcome,company=company,day=day.isoformat() if day else None,
        user_id=user_id,conversation_id=conversation_id))


@router.get('/traces/{trace_id}')
async def trace_detail(trace_id: uuid.UUID):
    from ...documents.research_metrics import ResearchMetrics
    item=await run_in_threadpool(lambda:ResearchMetrics(get_settings().admin_ingestion_directory).detail(str(trace_id)))
    if not item:raise HTTPException(404,detail='TRACE_NOT_FOUND')
    return item


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['APPROVED', 'REJECTED', 'QUARANTINED']
    note: str = Field(min_length=3, max_length=2000)


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    article_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class Deletion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    article_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class Search(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@router.get('/source')
async def source():
    return await run_in_threadpool(lambda: queue().config())


@router.put('/source')
async def configure(payload: SourceConfig, principal=Depends(access)):
    def save():
        q = queue(); value = q.config(payload.model_dump())
        q.audit(str(principal.user_id), 'SOURCE_CONFIG', 'fireant')
        return value
    return await run_in_threadpool(save)


@router.post('/crawl', status_code=202)
async def crawl(tasks: BackgroundTasks, principal=Depends(access),
                limit: int | None=Query(None,ge=1,le=500),symbol: str | None=Query(None,pattern='^[A-Z]{3}$')):
    return await _execute_workflow(workflows.crawl, queue, tasks.add_task, principal.user_id, limit, symbol)


@router.get('/corpus')
async def corpus_versions():
    """Read-only list of corpus versions in the shared DB and which one chat is serving."""
    from ...core.db import get_pool
    from ...documents.admin_corpus import list_versions
    settings = get_settings()
    serving = await run_in_threadpool(lambda: queue().serving_corpus(settings.research_corpus_version_id))
    try:
        async with get_pool().acquire() as conn:
            return await list_versions(conn, serving)
    except Exception:
        raise HTTPException(503, detail='CORPUS_UNAVAILABLE') from None


@router.get('/corpus/{corpus_id}/documents')
async def corpus_documents(corpus_id: uuid.UUID, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                           doc_type: str | None = Query(None, pattern='^[A-Z_]{1,40}$')):
    from ...core.db import get_pool
    from ...documents.admin_corpus import list_documents
    try:
        async with get_pool().acquire() as conn:
            page = await list_documents(conn, corpus_id, offset=offset, limit=limit, doc_type=doc_type)
    except Exception:
        raise HTTPException(503, detail='CORPUS_UNAVAILABLE') from None
    if page is None:
        raise HTTPException(404, detail='CORPUS_NOT_FOUND')
    return page


def _corpus_action_error(exc):
    code = str(exc)
    raise HTTPException(404 if code == 'CORPUS_NOT_FOUND' else 409, detail=code) from None


@router.post('/corpus/{corpus_id}/serve')
async def serve_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    """Switch Chat to an existing frozen corpus. Only moves the serving pointer; nothing is rewritten."""
    from ...core.db import get_pool
    from ...documents.admin_corpus import CorpusActionError, switch_serving
    settings = get_settings()
    async def publish(cid, index_id, actor):
        # Share the choice with the other machines; the local switch has already happened.
        from ...documents.admin_news_index import connect_writer
        from ...documents.shared_serving import best_effort_publish
        if not settings.admin_ingest_database_url: return False
        try:
            writer = await connect_writer(settings)
        except Exception:
            return False
        try:
            return await best_effort_publish(writer, cid, index_id, actor)
        finally:
            await writer.close()
    try:
        async with get_pool().acquire() as conn:
            return await switch_serving(conn, queue(), corpus_id, settings.research_corpus_version_id, str(principal.user_id), publish)
    except CorpusActionError as exc:
        _corpus_action_error(exc)
    except Exception:
        raise HTTPException(503, detail='CORPUS_UNAVAILABLE') from None


async def _archive(corpus_id, principal, archived):
    from ...documents.admin_corpus import CorpusActionError, set_archived
    from ...documents.admin_news_index import connect_writer
    settings = get_settings()
    if not settings.admin_ingest_database_url:
        raise HTTPException(503, detail='ADMIN_INGEST_DATABASE_URL_REQUIRED')
    try:
        writer = await connect_writer(settings)
        try:
            return await set_archived(writer, queue(), corpus_id, archived, settings.research_corpus_version_id, str(principal.user_id))
        finally:
            await writer.close()
    except CorpusActionError as exc:
        _corpus_action_error(exc)
    except Exception:
        raise HTTPException(503, detail='CORPUS_UNAVAILABLE') from None


@router.post('/corpus/{corpus_id}/archive')
async def archive_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    return await _archive(corpus_id, principal, True)


@router.post('/corpus/{corpus_id}/restore')
async def restore_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    return await _archive(corpus_id, principal, False)


def _key_store():
    from ...b1_answering.providers.key_store import KeyStore
    settings = get_settings()
    return KeyStore(settings.admin_ingestion_directory, settings.gemini_keys_secret.get_secret_value())


def _env_keys():
    from ...b1_answering.providers.key_pool import parse_keys
    settings = get_settings()
    return parse_keys(settings.gemini_api_key.get_secret_value(), settings.gemini_api_keys.get_secret_value())


def _env_key_fingerprints():
    from ...b1_answering.providers.key_store import fingerprint
    return {fingerprint(k) for k in _env_keys()}


def _key_error(exc):
    code = str(exc)
    status = {'KEY_NOT_FOUND': 404, 'KEY_STORE_DISABLED': 503}.get(code, 422 if code in ('KEY_FORMAT_INVALID', 'KEY_LABEL_INVALID') else 409)
    raise HTTPException(status, detail=code) from None


async def _json_body(request: Request):
    """Parse the body by hand: validation errors from a model would echo the submitted key back."""
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(422, detail='KEY_BODY_INVALID') from None
    if not isinstance(data, dict):
        raise HTTPException(422, detail='KEY_BODY_INVALID')
    return data


def _key_view():
    from ...b1_answering.providers.key_pool import active_status
    from ...b1_answering.providers.key_store import MAX_KEYS, env_key_id, fingerprint
    store = _key_store()
    switched_off = store.disabled_env()
    # Keys in .env, including the ones switched off (those are no longer in the rotation list).
    env = [{'id': env_key_id(k), 'position': number, 'last4': k[-4:], 'enabled': fingerprint(k) not in switched_off}
           for number, k in enumerate(_env_keys(), 1)]
    return {**active_status(), 'env': env, 'managed': store.list() if store.usable else [],
            'store': {'usable': store.usable, 'limit': MAX_KEYS}}


@router.get('/gemini-keys')
async def gemini_keys():
    """Key rotation state and the keys managed on the admin page. Never returns a key."""
    return await run_in_threadpool(_key_view)


@router.post('/gemini-keys', status_code=201)
async def add_gemini_key(request: Request, principal=Depends(access)):
    """Add a key. It is checked with Google first (no content is generated), then stored encrypted."""
    from ...b1_answering.providers.gemini import probe_key
    from ...b1_answering.providers.key_pool import active_status
    from ...b1_answering.providers.key_store import LABEL_FORMAT, refresh_active_source, validate_key
    data = await _json_body(request)
    label, key = data.get('label'), data.get('key')
    store = _key_store()
    try:
        if not store.usable: raise ValueError('KEY_STORE_DISABLED')
        validate_key(key)
        if not isinstance(label, str) or not LABEL_FORMAT.fullmatch(label.strip()): raise ValueError('KEY_LABEL_INVALID')
    except ValueError as exc:
        _key_error(exc)
    outcome = await probe_key(key.strip())
    if outcome == 'INVALID':
        raise HTTPException(409, detail='KEY_REJECTED')
    try:
        item = await run_in_threadpool(lambda: store.add(label, key, str(principal.user_id),
                                                        verified=outcome in ('OK', 'QUOTA'), extra_fingerprints=_env_key_fingerprints()))
    except ValueError as exc:
        _key_error(exc)
    queue().audit(str(principal.user_id), 'GEMINI_KEY_ADD', item['label'])
    refresh_active_source()
    return {'item': item, 'verification': outcome, 'restart_needed': not active_status()['configured']}


@router.post('/gemini-keys/{key_id}/test')
async def test_gemini_key(key_id: uuid.UUID):
    """Ask Google whether a stored key still works. Reads the key inside the backend only."""
    from ...b1_answering.providers.gemini import probe_key
    store = _key_store()
    secret = await run_in_threadpool(lambda: store.secret(str(key_id)))
    if secret is None:
        raise HTTPException(404, detail='KEY_NOT_FOUND')
    outcome = await probe_key(secret)
    await run_in_threadpool(lambda: store.mark_verified(str(key_id), outcome in ('OK', 'QUOTA')))
    return {'result': outcome}


@router.patch('/gemini-keys/env/{env_id}')
async def toggle_env_gemini_key(env_id: str, request: Request, principal=Depends(access)):
    """Switch a key from backend/.env off or on without editing the file. The last working key cannot be switched off."""
    from ...b1_answering.providers.key_store import env_key_id, fingerprint, refresh_active_source
    data = await _json_body(request)
    if not isinstance(data.get('enabled'), bool):
        raise HTTPException(422, detail='KEY_BODY_INVALID')
    keys = _env_keys()
    target = next((k for k in keys if env_key_id(k) == env_id), None)
    if target is None:
        raise HTTPException(404, detail='KEY_NOT_FOUND')
    store = _key_store()

    def change():
        if not data['enabled']:
            switched_off = store.disabled_env()
            others = [k for k in keys if k != target and fingerprint(k) not in switched_off]
            if not others and not (store.active_keys()[0] if store.usable else []):
                raise ValueError('KEY_LAST_ACTIVE')
        store.set_env_enabled(fingerprint(target), data['enabled'], str(principal.user_id))
    try:
        await run_in_threadpool(change)
    except ValueError as exc:
        _key_error(exc)
    queue().audit(str(principal.user_id), 'GEMINI_ENV_KEY_ENABLE' if data['enabled'] else 'GEMINI_ENV_KEY_DISABLE',
                  f'.env …{target[-4:]}')
    refresh_active_source()
    return {'item': {'id': env_id, 'enabled': data['enabled']}}


@router.patch('/gemini-keys/{key_id}')
async def toggle_gemini_key(key_id: uuid.UUID, request: Request, principal=Depends(access)):
    from ...b1_answering.providers.key_store import refresh_active_source
    data = await _json_body(request)
    if not isinstance(data.get('enabled'), bool):
        raise HTTPException(422, detail='KEY_BODY_INVALID')
    try:
        item = await run_in_threadpool(lambda: _key_store().set_enabled(str(key_id), data['enabled']))
    except ValueError as exc:
        _key_error(exc)
    queue().audit(str(principal.user_id), 'GEMINI_KEY_ENABLE' if data['enabled'] else 'GEMINI_KEY_DISABLE', item['label'])
    refresh_active_source()
    return {'item': item}


@router.delete('/gemini-keys/{key_id}')
async def delete_gemini_key(key_id: uuid.UUID, principal=Depends(access)):
    from ...b1_answering.providers.key_store import refresh_active_source
    try:
        label = await run_in_threadpool(lambda: _key_store().delete(str(key_id)))
    except ValueError as exc:
        _key_error(exc)
    queue().audit(str(principal.user_id), 'GEMINI_KEY_DELETE', label)
    refresh_active_source()
    return {'deleted': True}


class LimitsUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    values: dict[str, int] = Field(default_factory=dict, max_length=10)
    reason: str = Field(min_length=3, max_length=500)
    expected_version: str | None = None


def _limits_view(root):
    from ...b1_answering.core.policy import Limits
    from ...documents.limit_overrides import EDITABLE, LimitOverrides, apply
    store = LimitOverrides(root)
    version, overrides = store.current()
    base = Limits.load()
    fields = tuple(EDITABLE)
    return {'version': version, 'overrides': overrides,
            'defaults': {k: getattr(base, k) for k in fields},
            'effective': {k: getattr(apply(base, overrides), k) for k in fields},
            'bounds': {k: {'min': lo, 'max': hi} for k, (lo, hi) in EDITABLE.items()},
            'locked': {'model': base.model, 'max_cost_usd': base.max_cost_usd},
            'history': store.history()}


@router.get('/limits')
async def limits():
    return await run_in_threadpool(lambda: _limits_view(get_settings().admin_ingestion_directory))


@router.put('/limits')
async def update_limits(payload: LimitsUpdate, principal=Depends(access)):
    """Save a new version of the answering limits. Applied from the next question, no restart."""
    from ...documents.limit_overrides import LimitOverrides
    root = get_settings().admin_ingestion_directory

    def save():
        LimitOverrides(root).save(payload.values, str(principal.user_id), payload.reason, payload.expected_version)
        from ...documents.limit_overrides import limits_changed
        limits_changed()                      # chat in this process applies it from the next question
        queue().audit(str(principal.user_id), 'LIMITS_CONFIG', 'b1-limits')
        return _limits_view(root)
    return await run_in_threadpool(lambda: operation(save))


class EvaluationRun(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question_ids: list[str] = Field(min_length=1, max_length=40)


@router.get('/evaluation/questions')
async def evaluation_questions():
    from ...documents.evaluation_set import load_golden
    items = await run_in_threadpool(load_golden)
    return {'items': items, 'available': bool(items)}


@router.post('/evaluation/runs', status_code=202)
async def start_evaluation(payload: EvaluationRun, tasks: BackgroundTasks, principal=Depends(access)):
    """Ask the chosen golden questions through the live chat. Each one is a real chat request."""
    from ...documents.evaluation_runner import EvaluationStore, run_evaluation
    from ...documents.evaluation_set import load_golden
    from .research_chat import get_store
    golden = {item['id']: item for item in await run_in_threadpool(load_golden)}
    chosen = list(dict.fromkeys(payload.question_ids))
    if not golden: raise HTTPException(404, detail='EVALUATION_SET_NOT_FOUND')
    if any(qid not in golden for qid in chosen): raise HTTPException(422, detail='EVALUATION_UNKNOWN_QUESTION')
    try:
        engine = get_store().engine
    except Exception:
        raise HTTPException(503, detail='EVALUATION_ENGINE_UNAVAILABLE') from None
    if engine is None: raise HTTPException(503, detail='EVALUATION_ENGINE_UNAVAILABLE')
    store = EvaluationStore(get_settings().admin_ingestion_directory)
    ident = operation(lambda: store.create(str(principal.user_id), len(chosen)))
    queue().audit(str(principal.user_id), 'EVALUATION_RUN', ident)
    tasks.add_task(run_evaluation, store, engine, ident, [golden[qid] for qid in chosen])
    return {'run_id': ident, 'status': 'RUNNING', 'total': len(chosen)}


@router.get('/evaluation/runs')
async def evaluation_runs():
    from ...documents.evaluation_runner import EvaluationStore
    store = EvaluationStore(get_settings().admin_ingestion_directory)
    return {'items': await run_in_threadpool(store.list)}


@router.get('/evaluation/runs/{run_id}')
async def evaluation_run(run_id: uuid.UUID):
    from ...documents.evaluation_runner import EvaluationStore
    run = await run_in_threadpool(lambda: EvaluationStore(get_settings().admin_ingestion_directory).get(str(run_id)))
    if run is None: raise HTTPException(404, detail='EVALUATION_NOT_FOUND')
    return run


@router.post('/evaluation/runs/{run_id}/interrupt')
async def interrupt_evaluation(run_id: uuid.UUID, principal=Depends(access)):
    from ...documents.evaluation_runner import EvaluationStore
    store = EvaluationStore(get_settings().admin_ingestion_directory)
    try:
        await run_in_threadpool(lambda: store.interrupt(str(run_id)))
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == 'EVALUATION_NOT_FOUND' else 409, detail=str(exc)) from None
    return {'run_id': str(run_id), 'status': 'INTERRUPTED'}


@router.post('/pipeline', status_code=202)
async def pipeline(tasks: BackgroundTasks, principal=Depends(access),
                   limit: int | None=Query(None,ge=1,le=500),symbol: str | None=Query(None,pattern='^[A-Z]{3}$')):
    """Crawl now, then run the stages enabled in the source config (review, DB index, corpus switch)."""
    return await _execute_workflow(workflows.pipeline, queue, tasks.add_task, principal.user_id, limit, symbol, get_settings)


@router.get('/jobs')
async def jobs():
    return {'items': await run_in_threadpool(lambda: queue().jobs())}


@router.post('/jobs/{job_id}/interrupt')
async def interrupt(job_id: uuid.UUID, principal=Depends(access)):
    return await run_in_threadpool(lambda: operation(lambda: queue().interrupt(str(job_id), str(principal.user_id))))


@router.get('/articles')
async def articles(status: Literal['PENDING', 'APPROVED', 'REJECTED', 'QUARANTINED', 'INDEXED'] | None = None,
                   offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    def page():
        q = queue()
        return {'items':q.articles(status,offset,limit),'total':q.article_count(status),'offset':offset,'limit':limit}
    return await run_in_threadpool(page)


@router.post('/articles/delete')
async def delete_articles(payload: Deletion, principal=Depends(access)):
    """Delete approved articles in bulk (one id works too). Indexed articles are refused."""
    return await run_in_threadpool(lambda: operation(
        lambda: queue().delete_articles(str(principal.user_id), [str(i) for i in payload.article_ids])))


@router.delete('/articles/{article_id}')
async def delete_article(article_id: uuid.UUID, principal=Depends(access)):
    result = await run_in_threadpool(lambda: operation(
        lambda: queue().delete_articles(str(principal.user_id), [str(article_id)])))
    if result['skipped']:
        reason = result['skipped'][0]['reason']
        raise HTTPException(404 if reason == 'NOT_FOUND' else 409, detail='ARTICLE_' + reason)
    return result


@router.post('/auto-review')
async def auto_review(principal=Depends(access)):
    return await run_in_threadpool(lambda: queue().auto_review(str(principal.user_id)))


@router.post('/auto-review/recheck', status_code=202)
async def recheck_review(tasks: BackgroundTasks, principal=Depends(access)):
    return await _execute_workflow(workflows.recheck_review, queue, tasks.add_task, principal.user_id)


@router.get('/articles/selection')
async def article_selection():
    return await run_in_threadpool(lambda: queue().selection())


@router.get('/articles/{article_id}/chunks')
async def article_chunks(article_id: uuid.UUID, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
    return await _execute_workflow(workflows.article_chunks, queue, article_id, offset, limit)


@router.get('/articles/{article_id}')
async def article(article_id: uuid.UUID):
    return await run_in_threadpool(lambda: operation(lambda: queue().article(str(article_id))))


@router.post('/articles/{article_id}/review')
async def review(article_id: uuid.UUID, payload: Review, principal=Depends(access)):
    try:
        return await run_in_threadpool(
            workflows.review_article, queue, str(article_id), payload.decision, payload.note, str(principal.user_id)
        )
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from None


@router.post('/articles/{article_id}/ocr', status_code=202)
async def extract_source(article_id: uuid.UUID, tasks: BackgroundTasks, principal=Depends(access)):
    return await _execute_workflow(workflows.extract_source, queue, tasks.add_task, principal.user_id, article_id)


@router.post('/index', status_code=202)
async def index(payload: Selection, tasks: BackgroundTasks, principal=Depends(access)):
    return await _execute_workflow(workflows.index, queue, tasks.add_task, principal.user_id, payload.article_ids, get_settings)


@router.post('/jobs/{job_id}/activate')
async def publish(job_id: uuid.UUID, principal=Depends(access)):
    return await _execute_workflow(workflows.publish, queue, principal.user_id, job_id, get_settings)


@router.post('/jobs/{job_id}/retry', status_code=202)
async def retry_index(job_id: uuid.UUID, tasks: BackgroundTasks, principal=Depends(access)):
    return await _execute_workflow(workflows.retry_index, queue, tasks.add_task, principal.user_id, job_id, get_settings)


@router.post('/jobs/{job_id}/resume',status_code=202)
async def resume_job(job_id: uuid.UUID,tasks: BackgroundTasks,principal=Depends(access)):
    return await _execute_workflow(workflows.resume_job, queue, tasks.add_task, principal.user_id, job_id, get_settings)


@router.post('/jobs/{job_id}/search')
async def search(job_id: uuid.UUID, payload: Search):
    return await _execute_workflow(workflows.search, queue, job_id, payload.question)
