from fastapi import APIRouter, Depends, HTTPException

from ...auth.authorization import READ_ROLES, require_roles
from ...core.config import Settings, get_settings
from ...core.db import get_pool
from ...documents import search_application
from ...documents.application import DocumentFailure
from ...documents.embeddings import EmbeddingService, get_embedding_service
from ...documents.schemas import (FilteredSearchRequest, FilteredSearchResponse, PriceQueryRequest, PriceQueryResponse, SearchRequest, SearchResponse)

router = APIRouter(prefix="/api/search", tags=["search"])

V2_TRIAL_INDEX_ID = search_application.V2_TRIAL_INDEX_ID


async def _execute(use_case, *args):
    try:
        return await use_case(*args)
    except DocumentFailure as exc:
        raise HTTPException(exc.status_code, exc.detail) from None


@router.post("/price", response_model=PriceQueryResponse, dependencies=[Depends(require_roles(*READ_ROLES))])
async def price_search(payload: PriceQueryRequest) -> PriceQueryResponse:
    """Read exact price rows or calculate over them using fixed, read-only SQL."""
    return await _execute(search_application.price_search, payload, get_pool)


@router.post("/filtered", response_model=FilteredSearchResponse, dependencies=[Depends(require_roles(*READ_ROLES))])
async def filtered_search(
    payload: FilteredSearchRequest,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> FilteredSearchResponse:
    """Search one pinned database index with optional company/period/type filters."""
    return await _execute(search_application.filtered_search, payload, settings, embedder, get_pool)


@router.post("", response_model=SearchResponse, dependencies=[Depends(require_roles("RESEARCHER", "FINANCIAL_ANALYST", "EVALUATOR", "ADMINISTRATOR"))])
async def search(
    payload: SearchRequest,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> SearchResponse:
    return await _execute(search_application.search, payload, settings, embedder, get_pool)
