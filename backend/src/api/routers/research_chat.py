# """FastAPI router for authenticated web chat sessions."""
from __future__ import annotations

import logging
import jwt
from datetime import datetime
from typing import Literal, Optional
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from ...auth.service import read_access_token
from ...auth.authorization import current_principal, Principal
from ...core.config import get_settings
from ...retrieval_orchestration.chat_rate_limiter import ChatRateLimitError, chat_user_limiter
from ...retrieval_orchestration.chat_types import ChatError
from ...retrieval_orchestration.postgres_sessions import PostgresSessionStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/research/chat", tags=["research-chat"])


def _log_failure(operation: str, exc: Exception) -> None:
    """Log where an unexpected error happened without its message (it may hold DSNs, paths or user text)."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f'{tb.tb_frame.f_code.co_filename.rsplit("src", 1)[-1]}:{tb.tb_lineno}' if tb is not None else 'unknown'
    logger.error('research_chat_%s_failed type=%s at=%s', operation, type(exc).__name__, where)

_bearer_scheme = HTTPBearer(auto_error=False)
_market_services = (None, None)


def configure_market_services(live=None, news=None):
    """Bind existing app services; never create a second collector for chat."""
    global _market_services
    _market_services = (live, news)
    get_store.cache_clear()


def _intent_classifier(embedder):
    """Nhân's classify_intent bound to the app's shared BGE-M3 service (loaded once, reused)."""
    from ...retrieval_orchestration.intent_v2_classifier import classify_intent
    def classify(question, context):
        if not getattr(embedder, 'is_ready', True):
            raise RuntimeError('INTENT_MODEL_WARMING')
        return classify_intent(question, embedder=embedder, context=context)
    return classify


@lru_cache(maxsize=1)
def get_store() -> PostgresSessionStore:
    """Web history always uses Postgres, including fixture-mode web sessions."""
    from ...core.db import get_pool
    settings = get_settings()
    engine = None
    if settings.research_chat_live:
        from ...documents.embeddings import get_embedding_service
        from ...retrieval_orchestration.live_research import DenseEvidenceRetriever, LiveResearchService
        from ...b1_answering.core.policy import Limits
        from ...b1_answering.providers.gemini import GeminiProvider
        from ...retrieval_orchestration.market_research import MarketResearch
        from ...market_data.repository import FileMarketDataRepository
        from ...market_data.analysis_queries import get_price_trend
        from ...financial.health_db import get_financial_health, get_screening_health, get_yoy_comparison
        from ...documents.admin_news_chat import AdminNewsChat
        from ...documents.admin_ingestion import Queue
        from .hybrid_router import run_routed_chat_answer
        limits = Limits.load()
        provider = None
        from ...b1_answering.providers.key_pool import parse_keys, set_active
        from ...b1_answering.providers.key_store import set_key_source
        keys = parse_keys(settings.gemini_api_key.get_secret_value(), settings.gemini_api_keys.get_secret_value())
        from ...b1_answering.providers.key_store import CachedKeys, KeyStore
        key_source = CachedKeys(keys, KeyStore(settings.admin_ingestion_directory, settings.gemini_keys_secret.get_secret_value()))
        start_keys = key_source()[0]            # .env keys plus enabled keys added from the admin page
        if start_keys and settings.b1_gemini_free_tier_confirmed:
            provider = GeminiProvider(limits, api_keys=start_keys, key_source=key_source, free_tier_confirmed=True)
            set_active(provider.pool)
            set_key_source(key_source)
        from ...b1_answering.providers.openai import OpenAIProvider
        from ...b1_answering.providers.failover import FailoverProvider
        from ...documents.api_budget import CachedBudgetGate
        budget_gate = CachedBudgetGate(settings.admin_ingestion_directory)
        fallback_source = CachedKeys([], KeyStore(settings.admin_ingestion_directory,
                                      settings.gemini_keys_secret.get_secret_value(), provider='openai'))
        if provider is not None or fallback_source()[0]:
            fallback = OpenAIProvider(limits, key_source=fallback_source, model=settings.openai_model)
            provider = FailoverProvider(
                provider,
                fallback,
                primary_timeout=settings.gemini_failover_timeout_seconds,
                fallback_allowed=lambda: budget_gate.can_use_paid_model(settings.openai_model),
            )
        retriever = DenseEvidenceRetriever(get_pool(), get_embedding_service(),
                                   corpus_version_id=settings.research_corpus_version_id,
                                   model_ref=settings.embedding_model_ref,
                                   backend=settings.research_retrieval_backend,
                                   corpus_resolver=lambda: Queue(settings.admin_ingestion_directory).serving_corpus(settings.research_corpus_version_id))
        from ...retrieval_orchestration.web_chat_router import WebChatRouter, Neo4jChatRetriever
        from .hybrid_router import get_router_engine
        from .graph_viewer import get_graph_reader, get_ticker_map
        routed = WebChatRouter(get_router_engine, Neo4jChatRetriever(retriever, get_graph_reader, get_ticker_map),
                               retriever, timeout=min(settings.research_retrieval_timeout_seconds, 30))
        from ...documents.limit_overrides import BackgroundLimits as CachedLimits
        from ...retrieval_orchestration.price_analytics import PriceAnalytics, PriceStore
        from ...market_data.entrade_intraday import get_entrade_intraday_quote
        engine = LiveResearchService(
            retriever,
            provider=provider, limits=limits, limits_source=CachedLimits(settings.admin_ingestion_directory),
            daily_budget_gate=budget_gate,
            retrieval_timeout=settings.research_retrieval_timeout_seconds,
            market=MarketResearch(FileMarketDataRepository(), services=lambda: (_market_services[0], None),
                                  trend_reader=lambda symbol, as_of=None: get_price_trend(get_pool(), symbol, as_of, supplement=True),
                                  health_reader=lambda symbol: get_financial_health(get_pool(), symbol),
                                  screening_health_reader=lambda symbols: get_screening_health(get_pool(), symbols),
                                  yoy_reader=lambda symbol, metrics: get_yoy_comparison(get_pool(), symbol, metrics),
                                  supplement_entrade=True),
            admin_news=AdminNewsChat(get_pool(), get_embedding_service(), settings, retriever=retriever),
            hybrid_router=routed,
            prices=PriceAnalytics(PriceStore(get_pool(), supplement_recent=True)),
            intraday_reader=get_entrade_intraday_quote,
            intent_classifier=_intent_classifier(get_embedding_service()) if settings.intent_router_v2 else None,
            route_runner=run_routed_chat_answer,
            ai_first=settings.chat_ai_first_enabled,
        )
        from ...documents.research_metrics import ObservedResearch, ResearchMetrics
        engine = ObservedResearch(engine, ResearchMetrics(settings.admin_ingestion_directory), background=True)
    return PostgresSessionStore(
        get_pool(),
        engine=engine,
        max_sessions=getattr(settings, "chat_max_sessions_per_user", 200),
    )


def get_owner(
    principal: Principal = Depends(current_principal),
) -> str:
    """Recheck account activity so an admin suspension also blocks existing JWTs."""
    return str(principal.user_id)


class SendMessageRequest(BaseModel):
    model_config = {"extra": "forbid"}
    text: str = Field(..., min_length=1, max_length=4000)
    revision: int = Field(..., ge=0, strict=True)

    @field_validator("text")
    @classmethod
    def strip_text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Nội dung tin nhắn không được trống.")
        return v.strip()


class SessionSnapshot(BaseModel):
    session_id: str
    revision: int
    messages: list
    context: str
    execution_mode: str = "FIXTURE"


class SessionDescriptor(BaseModel):
    session_id: str
    preview: str
    saved_at: str
    turns: int


class SessionListResponse(BaseModel):
    items: list[SessionDescriptor]


@router.post("/sessions", response_model=SessionSnapshot, status_code=status.HTTP_201_CREATED)
async def create_session(
    owner: str = Depends(get_owner),
    store: PostgresSessionStore = Depends(get_store),
) -> dict:
    """Create a new chat session."""
    settings = get_settings()
    try:
        chat_user_limiter.check_session_create(
            owner, max_per_hour=getattr(settings, "chat_session_creates_per_hour", 60)
        )
        return await store.create(owner)
    except ChatRateLimitError as e:
        raise HTTPException(status_code=e.status, detail=e.message, headers={"Retry-After": str(e.retry_after)})
    except ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as exc:
        _log_failure('create', exc)
        raise HTTPException(status_code=503, detail="Lỗi hệ thống. Vui lòng thử lại.")


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    owner: str = Depends(get_owner),
    store: PostgresSessionStore = Depends(get_store),
) -> dict:
    """List all chat sessions for the authenticated user."""
    try:
        items = await store.list(owner)
        return {"items": items}
    except ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as exc:
        _log_failure('list', exc)
        raise HTTPException(status_code=503, detail="Lỗi hệ thống. Vui lòng thử lại.")


@router.get("/sessions/{session_id}", response_model=SessionSnapshot)
async def get_session(
    session_id: str,
    owner: str = Depends(get_owner),
    store: PostgresSessionStore = Depends(get_store),
) -> dict:
    """Get a specific chat session."""
    try:
        return await store.get(owner, session_id)
    except ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as exc:
        _log_failure('get', exc)
        raise HTTPException(status_code=503, detail="Lỗi hệ thống. Vui lòng thử lại.")


@router.post("/sessions/{session_id}/messages", response_model=SessionSnapshot)
async def send_message(
    session_id: str,
    body: SendMessageRequest,
    request: Request,
    owner: str = Depends(get_owner),
    store: PostgresSessionStore = Depends(get_store),
) -> dict:
    """Send a message to a chat session."""
    settings = get_settings()
    try:
        from ..chat_cancellation import while_connected
        with chat_user_limiter.turn_slot(
            owner,
            max_concurrent=getattr(settings, "chat_max_concurrent_turns", 3),
            max_per_minute=getattr(settings, "chat_rate_limit_per_minute", 30),
            max_per_day=getattr(settings, "chat_daily_quota_per_user", 300),
        ):
            return await while_connected(request, store.send(owner, session_id, body.text, body.revision))
    except ChatRateLimitError as e:
        raise HTTPException(status_code=e.status, detail=e.message, headers={"Retry-After": str(e.retry_after)})
    except ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as exc:
        _log_failure('send', exc)
        raise HTTPException(status_code=503, detail="Lỗi hệ thống. Vui lòng thử lại.")


@router.post("/sessions/{session_id}/resume", response_model=SessionSnapshot, status_code=status.HTTP_201_CREATED)
async def resume_session(
    session_id: str,
    owner: str = Depends(get_owner),
    store: PostgresSessionStore = Depends(get_store),
) -> dict:
    """Resume a chat session as a new child session."""
    settings = get_settings()
    try:
        chat_user_limiter.check_session_create(
            owner, max_per_hour=getattr(settings, "chat_session_creates_per_hour", 60)
        )
        return await store.resume(owner, session_id)
    except ChatRateLimitError as e:
        raise HTTPException(status_code=e.status, detail=e.message, headers={"Retry-After": str(e.retry_after)})
    except ChatError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except Exception as exc:
        _log_failure('resume', exc)
        raise HTTPException(status_code=503, detail="Lỗi hệ thống. Vui lòng thử lại.")


@router.get('/sessions/{session_id}/export')
async def export_session(session_id: str, format: Literal['pdf', 'xlsx', 'txt', 'json'] = 'txt',
                         owner: str = Depends(get_owner), store: PostgresSessionStore = Depends(get_store)):
    """Download the chat as a file: sourced summary, every question and answer, and the investment disclaimer."""
    import json
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import Response
    from ...retrieval_orchestration.chat_export import VIETNAM, build_export, render_txt
    try:
        doc = await store.export_doc(owner, session_id)
        data = build_export(doc)
        name = f"finmind-chat-{datetime.now(VIETNAM):%Y%m%d-%H%M}.{format}"
        if format in ('pdf', 'xlsx'):
            from ...retrieval_orchestration.chat_export_files import render_pdf, render_xlsx
            renderer, media = ((render_pdf, 'application/pdf') if format == 'pdf' else
                               (render_xlsx, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
            try:
                body = await run_in_threadpool(renderer, data)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=503, detail='Máy chủ chưa sẵn sàng xuất file. Vui lòng thử lại.') from exc
        elif format == 'json':
            body, media = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'), 'application/json; charset=utf-8'
        else:
            body, media = render_txt(data).encode('utf-8'), 'text/plain; charset=utf-8'
    except HTTPException:
        raise
    except ChatError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except Exception as exc:
        _log_failure('export', exc)
        raise HTTPException(status_code=503, detail='Lỗi hệ thống khi xuất hội thoại. Vui lòng thử lại.') from None
    return Response(body, media_type=media, headers={
        'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'private, no-store',
    })


@router.delete('/sessions/{session_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: str, owner: str = Depends(get_owner),
                         store: PostgresSessionStore = Depends(get_store)):
    try:
        await store.delete(owner, session_id)
    except ChatError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except Exception as exc:
        _log_failure('delete', exc)
        raise HTTPException(status_code=503, detail='Lỗi hệ thống. Vui lòng thử lại.')
