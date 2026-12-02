"""HTTP endpoints for graph queries and source detail."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from ...auth.authorization import READ_ROLES, require_roles
from ...graph import application
from ...graph.registry import get_ticker_map
from ...graph.source_repository import lookup_sources
from ...graph.viewer import GraphViewerReader
from ..dependencies import get_graph_reader

router = APIRouter(prefix="/api/graph", tags=["graph-viewer"], dependencies=[Depends(require_roles(*READ_ROLES))])


def get_source_lookup():
    return lookup_sources


def _http_error(exc):
    return HTTPException(exc.status_code, detail=exc.detail)


@router.get("/versions")
def list_versions(reader: GraphViewerReader = Depends(get_graph_reader)) -> dict:
    try:
        return application.list_versions(reader)
    except application.GraphFailure as exc:
        raise _http_error(exc) from None


@router.get("/entities")
def search_entities(
    graph_version_id: str,
    q: str = Query("", max_length=100),
    type: str | None = None,
    limit: int = Query(20, ge=1, le=50),
    reader: GraphViewerReader = Depends(get_graph_reader),
    tickers: dict = Depends(get_ticker_map),
) -> dict:
    try:
        return application.search_entities(graph_version_id, q, type, limit, reader, tickers)
    except application.GraphFailure as exc:
        raise _http_error(exc) from None


@router.get("/neighborhood")
def neighborhood(
    graph_version_id: str,
    entity_id: str = Query(..., min_length=1, max_length=200),
    hops: int = Query(2, ge=1, le=2),
    relation_type: list[str] = Query(default=[]),
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    reader: GraphViewerReader = Depends(get_graph_reader),
    tickers: dict = Depends(get_ticker_map),
) -> dict:
    try:
        return application.neighborhood(graph_version_id, entity_id, hops, relation_type, from_, to, limit, reader, tickers)
    except application.GraphFailure as exc:
        raise _http_error(exc) from None


@router.get("/relations/{relation_id}")
async def relation_detail(
    relation_id: str,
    graph_version_id: str,
    reader: GraphViewerReader = Depends(get_graph_reader),
    lookup=Depends(get_source_lookup),
) -> dict:
    try:
        return await application.relation_detail(relation_id, graph_version_id, reader, lookup)
    except application.GraphFailure as exc:
        raise _http_error(exc) from None
