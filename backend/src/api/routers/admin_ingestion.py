"""Admin collection/review/index actions; each request rechecks server grants."""
import uuid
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
from ..dependencies import create_ingestion_queue
from ...documents import admin_application as workflows
from ...documents import admin_key_application as key_workflows

access = require_roles('ADMINISTRATOR')
router = APIRouter(prefix='/api/v1/admin/ingestion', tags=['admin-ingestion'], dependencies=[Depends(access)])


def queue():
    return create_ingestion_queue(get_settings())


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

    initialization = {
        key: getattr(request.app.state, key + '_warmup', {}).get('status', 'not_started')
        for key in ('research', 'router')
    }
    return await workflows.ingestion_overview(queue, get_settings(), get_pool, initialization)


@router.get('/audit')
async def audit_events(offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                       category: Literal['operation', 'review'] | None = None):
    return await run_in_threadpool(workflows.list_audit_events, queue, offset, limit, category)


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
    return await _execute_workflow(workflows.budget, get_settings)


@router.put('/budget')
async def configure_budget(payload: BudgetConfig,principal=Depends(access)):
    return await _execute_workflow(workflows.configure_budget, payload, principal.user_id, queue, get_settings)


@router.get('/traces')
async def traces(offset: int=Query(0,ge=0),limit: int=Query(30,ge=1,le=100),
    outcome: Literal['SUCCESS','ERROR','INSUFFICIENT_EVIDENCE','CLARIFICATION','OTHER'] | None=None,
    company: str | None=Query(None,pattern=r'^[A-Z0-9]{1,15}$'),day: date | None=None,
    user_id: uuid.UUID | None=None,conversation_id: uuid.UUID | None=None):
    return await _execute_workflow(workflows.traces, get_settings, offset, limit, outcome, company, day, user_id, conversation_id)


@router.get('/traces/{trace_id}')
async def trace_detail(trace_id: uuid.UUID):
    return await _execute_workflow(workflows.trace_detail, get_settings, trace_id)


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
    return await run_in_threadpool(workflows.read_source_config, queue)


@router.put('/source')
async def configure(payload: SourceConfig, principal=Depends(access)):
    return await run_in_threadpool(workflows.configure_source, queue, payload.model_dump(), str(principal.user_id))


@router.post('/crawl', status_code=202)
async def crawl(tasks: BackgroundTasks, principal=Depends(access),
                limit: int | None=Query(None,ge=1,le=500),symbol: str | None=Query(None,pattern='^[A-Z]{3}$')):
    return await _execute_workflow(workflows.crawl, queue, tasks.add_task, principal.user_id, limit, symbol)


@router.get('/corpus')
async def corpus_versions():
    """Read-only list of corpus versions in the shared DB and which one chat is serving."""
    return await _execute_workflow(workflows.corpus_versions, get_settings, queue)


@router.get('/corpus/{corpus_id}/documents')
async def corpus_documents(corpus_id: uuid.UUID, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                           doc_type: str | None = Query(None, pattern='^[A-Z_]{1,40}$')):
    return await _execute_workflow(workflows.corpus_documents, corpus_id, offset, limit, doc_type)


@router.post('/corpus/{corpus_id}/serve')
async def serve_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    """Switch Chat to an existing frozen corpus. Only moves the serving pointer; nothing is rewritten."""
    return await _execute_workflow(workflows.serve_corpus, corpus_id, principal.user_id, get_settings, queue)


@router.post('/corpus/{corpus_id}/archive')
async def archive_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    return await _execute_workflow(workflows.set_corpus_archive, corpus_id, principal.user_id, True, get_settings, queue)


@router.post('/corpus/{corpus_id}/restore')
async def restore_corpus(corpus_id: uuid.UUID, principal=Depends(access)):
    return await _execute_workflow(workflows.set_corpus_archive, corpus_id, principal.user_id, False, get_settings, queue)


async def _json_body(request: Request):
    """Parse the body by hand: validation errors from a model would echo the submitted key back."""
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(422, detail='KEY_BODY_INVALID') from None
    if not isinstance(data, dict):
        raise HTTPException(422, detail='KEY_BODY_INVALID')
    return data


@router.get('/gemini-keys')
async def gemini_keys():
    """Key rotation state and the keys managed on the admin page. Never returns a key."""
    return await _execute_workflow(key_workflows.gemini_keys, get_settings)


@router.post('/gemini-keys', status_code=201)
async def add_gemini_key(request: Request, principal=Depends(access)):
    """Add a key. It is checked with Google first (no content is generated), then stored encrypted."""
    return await _execute_workflow(key_workflows.add_gemini_key, await _json_body(request), principal.user_id, get_settings, queue)


@router.post('/gemini-keys/{key_id}/test')
async def test_gemini_key(key_id: uuid.UUID):
    """Ask Google whether a stored key still works. Reads the key inside the backend only."""
    return await _execute_workflow(key_workflows.test_gemini_key, key_id, get_settings)


@router.patch('/gemini-keys/env/{env_id}')
async def toggle_env_gemini_key(env_id: str, request: Request, principal=Depends(access)):
    """Switch a key from backend/.env off or on without editing the file. The last working key cannot be switched off."""
    return await _execute_workflow(key_workflows.toggle_env_gemini_key, env_id, await _json_body(request), principal.user_id, get_settings, queue)


@router.patch('/gemini-keys/{key_id}')
async def toggle_gemini_key(key_id: uuid.UUID, request: Request, principal=Depends(access)):
    return await _execute_workflow(key_workflows.toggle_gemini_key, key_id, await _json_body(request), principal.user_id, get_settings, queue)


@router.delete('/gemini-keys/{key_id}')
async def delete_gemini_key(key_id: uuid.UUID, principal=Depends(access)):
    return await _execute_workflow(key_workflows.delete_gemini_key, key_id, principal.user_id, get_settings, queue)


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
        workflows.audit_operator_action(queue, str(principal.user_id), 'LIMITS_CONFIG', 'b1-limits')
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
    workflows.audit_operator_action(queue, str(principal.user_id), 'EVALUATION_RUN', ident)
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
    return await run_in_threadpool(workflows.list_jobs, queue)


@router.post('/jobs/{job_id}/interrupt')
async def interrupt(job_id: uuid.UUID, principal=Depends(access)):
    return await run_in_threadpool(lambda: operation(lambda: workflows.interrupt_job(queue, str(job_id), str(principal.user_id))))


@router.get('/articles')
async def articles(status: Literal['PENDING', 'APPROVED', 'REJECTED', 'QUARANTINED', 'INDEXED'] | None = None,
                   offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    return await run_in_threadpool(workflows.list_articles, queue, status, offset, limit)


@router.post('/articles/delete')
async def delete_articles(payload: Deletion, principal=Depends(access)):
    """Delete approved articles in bulk (one id works too). Indexed articles are refused."""
    return await run_in_threadpool(lambda: operation(
        lambda: workflows.delete_articles(queue, str(principal.user_id), [str(i) for i in payload.article_ids])))


@router.delete('/articles/{article_id}')
async def delete_article(article_id: uuid.UUID, principal=Depends(access)):
    result = await run_in_threadpool(lambda: operation(
        lambda: workflows.delete_articles(queue, str(principal.user_id), [str(article_id)])))
    if result['skipped']:
        reason = result['skipped'][0]['reason']
        raise HTTPException(404 if reason == 'NOT_FOUND' else 409, detail='ARTICLE_' + reason)
    return result


@router.post('/auto-review')
async def auto_review(principal=Depends(access)):
    return await run_in_threadpool(workflows.auto_review_articles, queue, str(principal.user_id))


@router.post('/auto-review/recheck', status_code=202)
async def recheck_review(tasks: BackgroundTasks, principal=Depends(access)):
    return await _execute_workflow(workflows.recheck_review, queue, tasks.add_task, principal.user_id)


@router.get('/articles/selection')
async def article_selection():
    return await run_in_threadpool(workflows.article_selection, queue)


@router.get('/articles/{article_id}/chunks')
async def article_chunks(article_id: uuid.UUID, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
    return await _execute_workflow(workflows.article_chunks, queue, article_id, offset, limit)


@router.get('/articles/{article_id}')
async def article(article_id: uuid.UUID):
    return await run_in_threadpool(lambda: operation(lambda: workflows.read_article(queue, str(article_id))))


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
