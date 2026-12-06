"""FinMind backend: auth, market data, Vector RAG and corpus research chat.

Research chat defaults to a pinned corpus and verified sources. Gemini is enabled
only with a configured key and explicit Free Tier confirmation; fixture CLI remains separate.
"""

from contextlib import asynccontextmanager
import asyncio
import logging
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from .documents.chunk_reconstruction import ReconstructionError

from .api.routers import auth, documents, search, market_data, research_chat, hybrid_router, graph_viewer, admin_jobs
from .market_data.app import lifespan as market_lifespan
from .core.config import get_settings
from .core.db import connect, disconnect
from .api.routers import admin_ingestion
from .api.routers import admin_users
from .api.routers import news_graph_review
from .api.routers import watchlist, companies


settings = get_settings()
logger = logging.getLogger('uvicorn.error')


async def warmup_research(app: FastAPI):
    """Finish shared retrieval initialization before accepting the first request."""
    app.state.research_warmup = {'status': 'disabled'}
    app.state.router_warmup = {'status': 'disabled'}
    app.state.intent_warmup = {'status': 'disabled'}
    if not settings.research_chat_live or not settings.research_warmup_enabled:
        return
    started = time.monotonic()
    app.state.research_warmup = {'status': 'warming'}
    app.state.router_warmup = {'status': 'warming'}
    app.state.intent_warmup = {'status': 'waiting_for_embedding' if getattr(settings, 'intent_router_v2', False) else 'disabled'}
    logger.info('Research warmup started: loading embedding model and retrieval cache')
    router_timed_out = False
    try:
        await asyncio.wait_for(
            asyncio.to_thread(hybrid_router.warmup_router),
            timeout=settings.research_warmup_timeout_seconds,
        )
    except (TimeoutError, asyncio.TimeoutError):
        router_timed_out = True
        app.state.router_warmup = {'status': 'failed', 'reason_code': 'WARMUP_TIMEOUT'}
        logger.warning('Hybrid router warmup timed out; the first request will retry')
    except Exception:
        app.state.router_warmup = {'status': 'failed', 'reason_code': 'ROUTER_WARMUP_FAILED'}
        logger.warning('Hybrid router warmup failed; the first request will retry')
    else:
        app.state.router_warmup = {'status': 'ready'}
        logger.info('Hybrid router warmup ready')
    try:
        if router_timed_out:
            raise TimeoutError('WARMUP_TIMEOUT')
        remaining = max(0.001, settings.research_warmup_timeout_seconds - (time.monotonic() - started))
        try:
            store = research_chat.get_store()
            retriever = store.engine.retriever
        except RuntimeError:
            from .documents.embeddings import get_embedding_service
            from .retrieval_orchestration.live_research import DenseEvidenceRetriever
            retriever = DenseEvidenceRetriever(
                None,
                get_embedding_service(),
                corpus_version_id=settings.research_corpus_version_id,
                model_ref=settings.embedding_model_ref,
                backend=settings.research_retrieval_backend,
            )
        details = await asyncio.wait_for(retriever.warmup(), timeout=remaining)
    except Exception as exc:
        # Do not expose raw exceptions: DB/model errors may contain credentials/paths.
        is_timeout = isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or 'TIMEOUT' in str(getattr(exc, 'code', ''))
        code = 'WARMUP_TIMEOUT' if is_timeout else 'WARMUP_FAILED'
        app.state.research_warmup = {'status': 'failed', 'reason_code': code,
                                    'elapsed_seconds': round(time.monotonic()-started, 2)}
        logger.warning('Research warmup failed (%s); retrieval will retry on demand', code)
    else:
        app.state.research_warmup = {'status': 'ready', **details,
                                    'elapsed_seconds': round(time.monotonic()-started, 2)}
        logger.info('Research warmup ready (%.2fs)', time.monotonic()-started)
        classifier = getattr(store.engine, 'intent_classifier', None)
        if classifier is not None:
            app.state.intent_warmup = {'status': 'warming'}
            try:
                from .retrieval_orchestration.intent_gate_v2 import decide
                question = 'Ai là Chủ tịch FPT?'
                classified = await asyncio.wait_for(asyncio.to_thread(classifier, question, None), 15)
                if decide(classified, question) is None:
                    raise ValueError('INVALID_INTENT_CONTRACT')
            except Exception:
                app.state.intent_warmup = {'status': 'failed', 'reason_code': 'INTENT_WARMUP_FAILED'}
                logger.warning('Intent classifier warmup failed; deterministic routing remains available')
            else:
                app.state.intent_warmup = {'status': 'ready'}


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect()
    app.state.admin_news_queue_root=get_settings().admin_ingestion_directory
    research_chat.get_store.cache_clear()
    try:
        async with market_lifespan(app):
            research_chat.configure_market_services(getattr(app.state, 'live', None), getattr(app.state, 'news', None))
            # Serve auth and health without waiting for model/cache initialization.
            # The chat shares this task's model lock and hybrid cache lock.
            warmup_task = asyncio.create_task(warmup_research(app), name='research-warmup')
            async def recover_queue():
                from .core.db import get_pool
                from .documents.admin_ingestion import Queue
                from .documents.crawl_notifications import flush_pending_job_notifications
                from .documents.job_recovery import recover_stopped_jobs
                while True:
                    try:
                        q_inst = Queue(get_settings().admin_ingestion_directory)
                        await asyncio.to_thread(recover_stopped_jobs, q_inst)
                        await asyncio.to_thread(
                            flush_pending_job_notifications,
                            q_inst,
                            pool=get_pool(),
                            settings=get_settings(),
                        )
                    except Exception:
                        logger.warning('admin_job_recovery_unavailable')
                    await asyncio.sleep(15)
            recovery_task=asyncio.create_task(recover_queue(),name='admin-job-recovery')
            from .core.db import get_pool
            from .documents.shared_serving import refresh_loop
            serving_task=asyncio.create_task(refresh_loop(get_pool),name='shared-serving-corpus')
            app.state.research_warmup_task = warmup_task
            await asyncio.sleep(0)
            try:
                yield
            finally:
                for background in (recovery_task, serving_task):
                    background.cancel()
                    try:await background
                    except asyncio.CancelledError:pass
                # Keep the event loop and DB pool alive until bounded warmup finishes.
                await warmup_task
    finally:
        research_chat.configure_market_services()
        await disconnect()


app = FastAPI(title="FinMind Vector RAG API", version="0.1.0", lifespan=lifespan)


@app.exception_handler(ReconstructionError)
async def source_reconstruction_error(request, exc):
    return JSONResponse(status_code=409, content={
        'detail': 'Không thể xác minh nội dung nguồn của kết quả. Cần kiểm tra hoặc lập chỉ mục lại nguồn.',
        'reason_code': exc.code,
    })

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        settings.frontend_origin,
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag", "Retry-After"],
)

app.include_router(documents.router)
app.include_router(search.router)
app.include_router(auth.router)
app.include_router(market_data.router)
app.include_router(research_chat.router)
app.include_router(hybrid_router.router)
app.include_router(graph_viewer.router)
app.include_router(admin_jobs.router)
app.include_router(admin_ingestion.router)
app.include_router(admin_users.router)
app.include_router(news_graph_review.router)
app.include_router(watchlist.router)
app.include_router(companies.router)

@app.get("/")
async def root() -> dict:
    return {"message": "FinMind Backend API is running successfully!", "health": "/api/health"}


class _InternalJobNotificationRelay(BaseModel):
    job_id: str = Field(min_length=1, max_length=128)
    token: str = Field(min_length=32, max_length=256)


@app.post("/api/v1/internal/job-notification-relay", include_in_schema=False)
async def internal_job_notification_relay(
    payload: _InternalJobNotificationRelay,
    request: Request,
) -> dict:
    client_host = request.client.host if request.client else ""
    if (
        client_host not in {"127.0.0.1", "::1", "testclient"}
        or "x-forwarded-for" in request.headers
        or "x-real-ip" in request.headers
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    from .core.db import get_pool
    from .documents.admin_ingestion import Queue
    from .documents.crawl_notifications import consume_and_send_relayed_notification

    cfg = get_settings()
    try:
        pool = get_pool()
    except Exception:
        pool = None
    sent = await run_in_threadpool(
        lambda: consume_and_send_relayed_notification(
            Queue(cfg.admin_ingestion_directory),
            payload.job_id,
            payload.token,
            pool=pool,
            settings=cfg,
        )
    )
    if not sent:
        raise HTTPException(status_code=403, detail="RELAY_NOT_ACCEPTED")
    return {"sent": True}


def _public_warmup_state(value: object) -> dict:
    if isinstance(value, dict):
        return {"status": str(value.get("status", "not_started"))}
    return {"status": "not_started"}


@app.get("/api/health")
async def health() -> dict:
    return {
        "status": "ok",
        "research_warmup": _public_warmup_state(getattr(app.state, 'research_warmup', None)),
        "router_warmup": _public_warmup_state(getattr(app.state, 'router_warmup', None)),
        "intent_warmup": _public_warmup_state(getattr(app.state, 'intent_warmup', None)),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000, reload=True)
