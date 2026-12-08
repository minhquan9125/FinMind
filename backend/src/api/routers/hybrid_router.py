"""End-to-end test and live-execution endpoints backed by the hybrid router."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from functools import lru_cache
from typing import Literal
from dataclasses import replace
import re

from fastapi import APIRouter, HTTPException, Depends
from ...auth.authorization import bearer, current_principal, READ_ROLES
from pydantic import BaseModel, ConfigDict, Field

from ...retrieval_orchestration.hybrid_router.decision_engine import (
    ArtifactPredictor,
    DecisionEngine,
    SessionScope,
    _normalize as normalize_router_question,
)
from ...retrieval_orchestration.hybrid_router.adapters import (
    LiveContentAdapter,
    LiveGraphAdapter,
    MockContentAdapter,
    MockGraphAdapter,
    UnavailableAdapter,
)
from ...core.config import get_settings

logger = logging.getLogger("uvicorn.error")

router = APIRouter(prefix="/api/hybrid-router", tags=["hybrid-router"])


async def router_access(credentials=Depends(bearer)):
    settings = get_settings()
    if (getattr(settings, "hybrid_router_mode", "mock") == "mock"
            and not getattr(settings, "research_corpus_version_id", None)):
        return  # Pure synthetic fixtures access no private data.
    principal = await current_principal(credentials)
    if not principal.roles.intersection(READ_ROLES):
        raise HTTPException(status_code=403, detail="Insufficient role")
    return principal


class RouterContextTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: str | None = None
    period: str | None = None
    reporting_entity: Literal["CONSOLIDATED", "PARENT"] | None = None
    reporting_entities: list[Literal["CONSOLIDATED", "PARENT"]] = Field(default_factory=list)
    measure_basis: str | None = None


class RouterContextPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    companies: list[str] = Field(default_factory=list, max_length=50)
    periods: list[str] = Field(default_factory=list, max_length=50)
    metric_code: str | None = Field(default=None, max_length=100)
    detected_industry: str | None = Field(default=None, max_length=100)
    entity_mentions: list[str] = Field(default_factory=list, max_length=50)
    topic: str | None = Field(default=None, max_length=100)
    source_type: str | None = Field(default=None, max_length=100)
    operation: str | None = Field(default=None, max_length=100)
    route_hint: Literal["VECTOR", "GRAPH", "BOTH"] | None = None
    reporting_entity: str | None = Field(default=None, max_length=100)
    reporting_entities: list[Literal["CONSOLIDATED", "PARENT"]] = Field(default_factory=list, max_length=10)
    targets: list[RouterContextTarget] = Field(default_factory=list, max_length=50)
    measure_basis: str | None = Field(default=None, max_length=100)
    person_name: str | None = Field(default=None, max_length=255)
    position_code: str | None = Field(default=None, max_length=100)
    event_type: str | None = Field(default=None, max_length=100)
    relation_types: list[str] = Field(default_factory=list, max_length=50)
    relation_direction: Literal['OUTGOING', 'INCOMING'] | None = None

    def to_session_scope(self) -> SessionScope:
        values = self.model_dump()
        values["targets"] = [target.model_dump(exclude_unset=True) for target in self.targets]
        for key in ("companies", "periods", "entity_mentions", "relation_types", "reporting_entities", "targets"):
            values[key] = tuple(values[key])
        return SessionScope(**values)


class RouterTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=4000)
    context: RouterContextPayload | None = None
    require_live: bool = False


@lru_cache(maxsize=1)
def get_router_engine() -> DecisionEngine:
    predictor = ArtifactPredictor()
    return DecisionEngine(predictor, threshold=predictor.threshold)


def _serving_corpus(settings):
    """Use the same published corpus pointer as the authenticated chat."""
    configured = getattr(settings, 'research_corpus_version_id', None)
    if not configured:
        return None
    directory = getattr(settings, 'admin_ingestion_directory', None)
    if not directory:
        return configured
    from ...documents.admin_ingestion import Queue
    return Queue(directory).serving_corpus(configured)


async def _coverage_periods(task):
    """Read real indexed reporting periods from the configured frozen corpus."""
    from ...core.db import get_pool
    settings = get_settings()
    index_id = getattr(settings, "hybrid_router_index_id", None) or None
    corpus_id = _serving_corpus(settings)
    if corpus_id:
        index_id = None  # the serving corpus identifies its own active index
    if not corpus_id or not task.params.get("companies"):
        return []
    async with get_pool().acquire() as conn:
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            rows = await conn.fetch("""
                SELECT DISTINCT CASE WHEN d.doc_type='ANNUAL_REPORT'
                  THEN coalesce(p.period_code,t.locator_json->>'period_code',substring(d.title from '((19|20)[0-9]{2})$'))
                  ELSE coalesce(p.period_code,t.locator_json->>'period_code') END AS period
                FROM public.text_chunks t
                JOIN public.documents d USING(document_id)
                JOIN public.index_versions i USING(index_version_id)
                JOIN public.corpus_versions cv ON cv.index_version_id=i.index_version_id
                JOIN public.corpus_documents cd ON cd.corpus_version_id=cv.corpus_version_id
                  AND cd.document_id=d.document_id AND cd.document_hash=d.sha256
                LEFT JOIN public.companies c USING(company_id)
                LEFT JOIN public.reporting_periods p USING(period_id)
                WHERE ($1::uuid IS NULL OR i.index_version_id=$1::uuid) AND cv.corpus_version_id=$2::uuid
                  AND i.status='ACTIVE' AND cv.status='FROZEN' AND t.superseded_at IS NULL
                  AND coalesce(c.symbol,t.locator_json->>'symbol')=ANY($3::text[])
                  AND d.doc_type=ANY($4::text[])
            """, index_id, corpus_id, task.params["companies"],
                [task.params.get("doc_type") or ("ANNUAL_REPORT" if task.adapter == "GRAPH" else "FINANCIAL_STATEMENT")])
    periods = set()
    requested = (task.params.get("periods") or [""])[0]
    for row in rows:
        raw = row["period"] or ""
        raw = re.sub(r"-YEAR$", "", raw)
        if not re.fullmatch(r"\d{4}(?:-Q[1-4])?", raw):
            continue
        if requested.startswith("LATEST_YEAR-Q") and not raw.endswith(requested[-3:]):
            continue
        if requested not in {"LATEST_AVAILABLE_PERIOD", "LATEST_PUBLISHED_PERIOD"} and not requested.startswith("LATEST_YEAR-Q"):
            continue
        periods.add(raw)
    return [max(periods, key=lambda p: (int(p[:4]), int(p[-1]) if "-Q" in p else 4, "-Q" not in p))] if periods else []


def _with_coverage(engine, event_loop):
    settings = get_settings()
    if not getattr(settings, "research_corpus_version_id", None):
        return engine
    def resolve(task):
        future = asyncio.run_coroutine_threadsafe(_coverage_periods(task), event_loop)
        try:
            return future.result(timeout=15)
        except Exception:
            future.cancel()
            raise
    return replace(engine, period_resolver=resolve)


def warmup_router() -> None:
    """Exercise the complete shared embedding and classifier path at startup."""
    engine = get_router_engine()
    engine.predictor.predict("Tổng tài sản FPT năm 2025?")


def _build_live_content_adapter(event_loop, corpus_id=None) -> LiveContentAdapter | None:
    """Build a LiveContentAdapter using the research chat's retriever pool."""
    try:
        settings = get_settings()
        corpus_version_id = corpus_id or _serving_corpus(settings)
        index_id = None if corpus_version_id else settings.hybrid_router_index_id
        if not index_id and corpus_version_id:
            from ...core.db import get_pool
            async def corpus_index():
                async with get_pool().acquire() as conn:
                    return await conn.fetchval("""SELECT cv.index_version_id::text
                        FROM corpus_versions cv JOIN index_versions i USING(index_version_id)
                        WHERE cv.corpus_version_id=$1::uuid AND cv.status='FROZEN' AND i.status='ACTIVE'""",
                        corpus_version_id)
            future = asyncio.run_coroutine_threadsafe(corpus_index(), event_loop)
            try:
                index_id = future.result(timeout=15)
            except Exception:
                future.cancel()
                raise
        if not index_id:
            logger.warning("hybrid_router_index_id not set; LiveContentAdapter unavailable")
            return None

        from ...vector_retrieval.backend import HybridRetriever
        from ...documents.embeddings import get_embedding_service
        from ...core.db import get_pool
        from pathlib import Path

        pool = get_pool()
        embedder = get_embedding_service()
        cache_path = (
            Path(__file__).resolve().parents[3]
            / "src/vector_retrieval/.cache"
            / (f"corpus-{corpus_version_id}.json" if corpus_version_id else f"{index_id}.json")
        )
        retriever = HybridRetriever(
            pool, embedder, corpus_version_id=corpus_version_id,
            **({"max_cache_age": 7 * 24 * 3600} if corpus_version_id else {}),
        )

        async def search_fn(question: str, company, period, top_k: int):
            return await retriever.search(
                question, index_id, str(cache_path),
                company=company, period=period,
                top_k=top_k, candidates=max(top_k * 5, 50),
            )

        async def scope_search_fn(question, company, period, top_k, *, reporting_entity=None,
                                  measure_basis=None, doc_type=None):
            from ...b1_answering.evidence.live_contract import reporting_entity_matches
            result = await retriever.search(question, index_id, str(cache_path), company=company,
                period=period, doc_type=doc_type, top_k=20, candidates=200,
                exact_period=doc_type == "FINANCIAL_STATEMENT")
            matching = []
            for hit in result.get("results") or []:
                header = (hit.get("text") or "").split("\n", 1)[0]
                if reporting_entity and not reporting_entity_matches(header, reporting_entity):
                    continue
                norm = normalize_router_question(header)
                if measure_basis == "YTD" and not re.search(r"\b(?:luy ke|ytd)\b", norm):
                    continue
                if measure_basis == "STANDALONE_QUARTER" and (
                        not re.search(r"\b(?:rieng quy|quy rieng)\b", norm)
                        or re.search(r"\b(?:luy ke|ytd|(?:6|9|12) thang|khong|chua|co the|du kien)\b", norm)
                        or "?" in header):
                    continue
                matching.append(hit)
            return {**result, "results": matching[:top_k]}

        async def price_search_fn(question, company, period):
            from ...documents.price_queries import query_price, PriceQueryError
            from datetime import date
            try:
                day = date.fromisoformat(period)
            except (ValueError, TypeError):
                return {"sources": [], "data": {}}
            try:
                return await query_price(pool, f"Giá {company} ngày {day:%d/%m/%Y}", company, period)
            except PriceQueryError:
                return {"sources": [], "data": {}}

        return LiveContentAdapter(search_fn, event_loop, top_k=5,
                                  scope_search_fn=scope_search_fn, price_search_fn=price_search_fn)
    except Exception as exc:
        logger.warning("LiveContentAdapter init failed: %s", exc)
        return None


def _registry_tickers() -> dict[str, str]:
    """Ticker -> company entity ID; a ticker claimed by two entities is left out."""
    default = Path(__file__).resolve().parents[2] / "sprint4_runtime" / "company.registry.json"
    rows = json.loads(Path(os.environ.get("SPRINT4_COMPANY_REGISTRY", default)).read_text("utf-8"))
    owners: dict[str, set[str]] = {}
    known_ids = set()
    for row in rows:
        known_ids.add(row["entity_id"])
        for ticker in row.get("ticker_aliases") or []:
            owners.setdefault(ticker.upper(), set()).add(row["entity_id"])
    resolved = {t: ids.pop() for t, ids in owners.items() if len(ids) == 1}
    for fallback_ticker, fallback_id in (
        ("ELC", "CMP-5e8ffe9a518de32ce4d6"),
        ("ITD", "CMP-243eb8962b2cfe01dd82"),
    ):
        if fallback_ticker not in resolved and fallback_id in known_ids:
            resolved[fallback_ticker] = fallback_id
    return resolved


def _build_live_graph_adapter(event_loop=None) -> LiveGraphAdapter | None:
    """Build a LiveGraphAdapter connecting to Neo4j."""
    try:
        from ...graph.graph_store import GraphStore
        store = GraphStore.from_environment()
        # WBS09: comma-separated READY graph versions to answer relationship questions.
        versions = [v.strip() for v in get_settings().sprint4_graph_versions.split(",") if v.strip()]
        if not versions:
            from ...graph.viewer import GraphViewerReader
            import uuid
            for version in GraphViewerReader(store.driver,database=store.database).versions():
                if version.get('serving_scope') or version.get('status')!='READY':continue
                try:uuid.UUID(str(version.get('corpus_id')))
                except (ValueError,TypeError):continue
                versions.append(version['graph_version_id'])
        from ...graph.relation_retrieval import RelationRetrieval
        adapter=LiveGraphAdapter(store, RelationRetrieval(store.driver, database=store.database),
                                versions, _registry_tickers())
        if event_loop is None:return adapter
        from ...retrieval_orchestration.hybrid_router.verified_graph import VerifiedPersonnelAdapter
        async def personnel(scope):
            from .research_chat import get_store
            return await get_store().engine.hybrid_router.graph_retriever.retrieve(scope)
        return VerifiedPersonnelAdapter(adapter,personnel,event_loop)
    except Exception as exc:
        logger.warning("LiveGraphAdapter init failed (Neo4j may be unavailable): %s", exc)
        return None


def _get_live_engine(event_loop, corpus_id=None) -> DecisionEngine:
    """Build a DecisionEngine with real adapters where available."""
    predictor = ArtifactPredictor()
    engine = DecisionEngine(predictor, threshold=predictor.threshold)

    content = _build_live_content_adapter(event_loop, corpus_id)
    graph = _build_live_graph_adapter(event_loop)

    if content is not None:
        engine.content_adapter = content
        logger.info("Hybrid router: LiveContentAdapter activated")
    else:
        engine.content_adapter = UnavailableAdapter("CONTENT", "CONTENT_NOT_READY")
        logger.warning("Hybrid router: LiveContentAdapter unavailable")

    if graph is not None:
        engine.graph_adapter = graph
        logger.info("Hybrid router: LiveGraphAdapter activated")
    else:
        engine.graph_adapter = UnavailableAdapter("GRAPH", "GRAPH_NOT_READY")
        logger.warning("Hybrid router: LiveGraphAdapter unavailable")

    return _with_coverage(engine, event_loop)


async def run_routed_chat_answer(question: str) -> dict | None:
    """Use the same live router for a persisted GRAPH/BOTH chat answer.

    VECTOR continues through the existing B1 chat path. This function never
    sends fixture evidence to an authenticated web conversation.
    """
    settings = get_settings()
    if settings.hybrid_router_mode != 'live':
        return None
    loop = asyncio.get_running_loop()
    corpus_id = _serving_corpus(settings)
    decision = await asyncio.to_thread(get_router_engine().decide, question)
    if decision.decision != 'SEARCH' or decision.route not in ('GRAPH', 'BOTH'):
        return None
    engine = await asyncio.to_thread(_get_live_engine, loop, corpus_id)
    execution = await asyncio.to_thread(engine.run, question)
    if execution.decision.route != decision.route or execution.decision.decision != 'SEARCH':
        message = 'Tuyến tìm kiếm thay đổi trong lúc xử lý; chưa thể gắn nguồn cho câu trả lời.'
        return {'status': 'INSUFFICIENT_EVIDENCE', 'reason_code': 'ROUTE_CHANGED',
                'message': message, 'execution_mode': 'LIVE', 'route': decision.route,
                'scope': execution.decision.scope.model_dump(),
                'evidence_pack': {'schema_version': 'router-v1', 'items': []},
                'answering': {'status': 'INSUFFICIENT_EVIDENCE', 'reason_code': 'ROUTE_CHANGED',
                              'message': message, 'claims': [], 'citations': [], 'draft': None},
                'routing': {'branch_states': execution.consolidation['branch_states'],
                            'execution_trace': execution.consolidation['execution_trace']}}
    from ...core.db import get_pool
    from ...retrieval_orchestration.routed_answer import compose_routed_answer, replay_pinned_source

    def replay(source):
        future = asyncio.run_coroutine_threadsafe(
            replay_pinned_source(get_pool(), source, corpus_id), loop)
        try:
            return future.result(timeout=15)
        except Exception:
            future.cancel()
            return None

    return await asyncio.to_thread(compose_routed_answer, execution, replay,
                                   corpus_version_id=corpus_id)


@router.post("/test", dependencies=[Depends(router_access)])
async def test_router(payload: RouterTestRequest) -> dict:
    """Return routing decision without executing adapters (mode-independent)."""
    context = None
    if payload.context is not None:
        context = payload.context.to_session_scope()
    engine = _with_coverage(get_router_engine(), asyncio.get_running_loop())
    decision = await asyncio.to_thread(
        engine.decide, payload.question, context=context
    )
    return {
        "decision": decision.decision,
        "route": decision.route,
        "scope": decision.scope.model_dump(),
        "clarification_question": decision.clarification_question,
        "reason_code": decision.reason_code,
        "route_reason": decision.route_reason,
        "model_version": decision.model_version,
        "normalized_question": normalize_router_question(payload.question),
        "tasks": [task.model_dump() for task in decision.tasks],
        "period_resolution_required": any(t.params.get("period_resolution_required") for t in decision.tasks),
    }


@router.post("/run", dependencies=[Depends(router_access)])
async def run_router(payload: RouterTestRequest) -> dict:
    """Execute routing decision AND run adapters (respects hybrid_router_mode)."""
    settings = get_settings()
    mode = settings.hybrid_router_mode
    if payload.require_live and mode != "live":
        raise HTTPException(status_code=503, detail={
            "code": "HYBRID_LIVE_NOT_ENABLED",
            "message": "Tuyến BOTH cần backend live; không trả dữ liệu fixture.",
        })

    context = None
    if payload.context is not None:
        context = payload.context.to_session_scope()

    if mode == "live":
        loop = asyncio.get_event_loop()
        engine = await asyncio.to_thread(_get_live_engine, loop, _serving_corpus(settings))
    else:
        engine = _with_coverage(get_router_engine(), asyncio.get_running_loop())

    result = await asyncio.to_thread(engine.run, payload.question, context=context)
    merged = result.consolidation

    return {
        "decision": result.decision.decision,
        "route": result.decision.route,
        "scope": result.decision.scope.model_dump(),
        "status": result.status,
        "reason_code": result.reason_code,
        "execution_mode": result.execution_mode,
        "evidence": merged["evidence"],
        "branch_states": merged["branch_states"],
        "execution_trace": merged["execution_trace"],
        "rejected_evidence": merged["rejected_evidence"],
        "alignment_warnings": merged["alignment_warnings"],
        "adapter_results": [
            {
                "task_id": ar.task_id,
                "adapter": ar.adapter,
                "status": ar.status,
                "reason_code": ar.reason_code,
                "provenance": ar.provenance,
                "evidence_count": len(ar.evidence),
                "data_count": len(ar.data),
            }
            for ar in result.adapter_results
        ],
    }
