"""Shared dependency wiring for graph consumers."""
from functools import lru_cache
import logging

from fastapi import HTTPException

from ..graph.viewer import GraphViewerReader

logger = logging.getLogger("uvicorn.error")


def create_ingestion_queue(settings):
    from ..documents.admin_ingestion import Queue

    return Queue(settings.admin_ingestion_directory)


@lru_cache(maxsize=1)
def _reader() -> GraphViewerReader:
    from ..graph.graph_store import GraphStore
    store = GraphStore.from_environment()
    return GraphViewerReader(store.driver, database=store.database)


def get_graph_reader() -> GraphViewerReader:
    try:
        return _reader()
    except Exception as exc:
        logger.warning("Graph viewer: Neo4j unavailable: %s", exc)
        raise HTTPException(
            503, detail={"code": "GRAPH_UNAVAILABLE", "message": "Không kết nối được graph."}
        ) from exc
