"""WBS15 Graph Viewer API: read-only, READY graph versions only (docs/sprint4/WBS15-graph-viewer-api-contract.md)."""

from __future__ import annotations

from datetime import date
import json
import logging
import uuid

from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired
from asyncio import to_thread

from .relation_retrieval import RELATION_TYPES
from .viewer import NODE_TYPES, SOURCE_SCOPE, SOURCE_TYPES, VersionNotFound, VersionNotReady

logger = logging.getLogger("uvicorn.error")

class GraphFailure(Exception):
    def __init__(self, status_code, code, message):
        super().__init__(message)
        self.status_code = status_code
        self.detail = {"code": code, "message": message}


def _require_evidence(value):
    """Do not present a published relation as verifiable without its source spans."""
    try:
        evidence = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        evidence = None
    if (not isinstance(evidence, list) or not evidence or
        any(not isinstance(e, dict) or
            not all(isinstance(e.get(k), str) and e[k].strip() for k in ('document_id', 'chunk_id', 'quote')) or
            not isinstance(e.get('locator'), dict) or not e['locator'] for e in evidence)):
        raise GraphFailure(502, 'GRAPH_EVIDENCE_MISSING', 'Quan hệ thiếu bằng chứng nguồn hợp lệ. Cần kiểm tra lại dữ liệu graph.')
    return evidence


def _call(fn, *args, **kwargs):
    """Map driver failures to the contract's error codes."""
    try:
        return fn(*args, **kwargs)
    except VersionNotFound as exc:
        raise GraphFailure(404, "GRAPH_VERSION_NOT_FOUND", "Không tìm thấy phiên graph.") from exc
    except VersionNotReady as exc:
        raise GraphFailure(409, "GRAPH_VERSION_NOT_READY", "Phiên graph chưa được công bố.") from exc
    except (ServiceUnavailable, SessionExpired) as exc:
        raise GraphFailure(503, "GRAPH_UNAVAILABLE", "Không kết nối được graph.") from exc
    except Neo4jError as exc:
        # Neo4j 5+: ClientError ...TransactionTimedOutClientConfiguration; older: TransientError ...TransactionTimedOut
        if "TimedOut" in (exc.code or ""):
            raise GraphFailure(504, "GRAPH_TIMEOUT", "Truy vấn graph quá thời gian.") from exc
        raise


def _version(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        # WBS08 test versions may use readable IDs; keep them but bound their size.
        if not value.strip() or len(value) > 100:
            raise GraphFailure(400, "INVALID_PARAMETER", "graph_version_id không hợp lệ.") from None
        return value


def _day(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise GraphFailure(400, "INVALID_PARAMETER", f"{name} phải có dạng YYYY-MM-DD.") from None


def _with_ticker(node: dict, tickers: dict[str, str]) -> dict:
    ticker = tickers.get(node["id"]) or node["attributes"].get("symbol")
    detail = ticker or node["attributes"].get("event_type")
    return {**node, "ticker": ticker, "detail": detail}


def list_versions(reader) -> dict:
    return {"versions": _call(reader.versions)}



def search_entities(graph_version_id, q, type, limit, reader, tickers) -> dict:
    if type is not None and type not in NODE_TYPES:
        raise GraphFailure(400, "INVALID_PARAMETER", "type phải là Company, Person hoặc Event.")
    version = _version(graph_version_id)
    meta = _call(reader.ready_version, version)
    query = q.strip()
    # A ticker is not stored on Neo4j nodes; resolve it through the same registry as the router.
    by_ticker = {t: e for e, t in tickers.items()}
    resolved = query if meta.get("serving_scope") == SOURCE_SCOPE else by_ticker.get(query.upper(), query)
    items, truncated = _call(reader.entities, version, resolved, type, limit)
    return {"meta": meta,
            "items": [_with_ticker(item, tickers) for item in items], "truncated": truncated}



def neighborhood(graph_version_id, entity_id, hops, relation_type, from_, to, limit, reader, tickers) -> dict:
    if not set(relation_type) <= RELATION_TYPES | SOURCE_TYPES:
        raise GraphFailure(400, "INVALID_PARAMETER", "relation_type không hợp lệ.")
    start, end = _day(from_, "from"), _day(to, "to")
    if start and end and start > end:
        raise GraphFailure(400, "INVALID_PARAMETER", "from phải trước hoặc bằng to.")
    version = _version(graph_version_id)
    meta = _call(reader.ready_version, version)
    allowed = SOURCE_TYPES if meta.get("serving_scope") == SOURCE_SCOPE else RELATION_TYPES
    if not set(relation_type) <= allowed:
        raise GraphFailure(400, "INVALID_PARAMETER", "relation_type không thuộc contract của phiên graph.")
    root = _call(reader.nodes, version, [entity_id]).get(entity_id)
    if root is None:
        raise GraphFailure(404, "ENTITY_NOT_FOUND", "Thực thể không có trong phiên graph này.")
    edges, truncated = _call(reader.neighborhood, version, entity_id, hops=hops,
                             relation_types=relation_type or None, start=start, end=end, limit=limit)
    for edge in edges:
        _require_evidence(edge.get('evidence'))
    ids = {entity_id} | {i for e in edges for i in (e["subject_id"], e["object_id"])}
    nodes = _call(reader.nodes, version, ids)
    return {
        "meta": {**meta, "root_id": entity_id, "hops": hops,
                 "filters": {"relation_type": relation_type, "from": start, "to": end},
                 "limit": limit, "truncated": truncated},
        "nodes": [_with_ticker(nodes[i], tickers) for i in sorted(ids) if i in nodes],
        "edges": [{
            "id": e["relation_id"], "source": e["subject_id"], "target": e["object_id"],
            "type": e["relation_type"], "attributes": e["attributes"],
            "temporal": {k: e[k] for k in ("as_of", "valid_from", "valid_to")},
            "review": {"status": e.get("review_status", "APPROVED"), "reviewer": e["reviewer"], "reviewed_at": e["reviewed_at"]},
            "evidence_count": len(e["evidence"]),
            "evidence_preview": ({"document_id": e["evidence"][0]["document_id"],
                                  "page": e["evidence"][0]["locator"].get("page"),
                                  "quote": e["evidence"][0]["quote"]} if e["evidence"] else None),
        } for e in edges],
    }



def _open(source: dict | None, locator: dict) -> dict:
    if source is None:
        return {"status": "UNAVAILABLE", "kind": None, "url": None, "page": None, "reason": "DOCUMENT_NOT_FOUND"}
    news = source["doc_type"] == "NEWS"
    kind = "WEB_ARTICLE" if news else "PDF_PAGE"
    page = None if news else locator.get("page")  # News has no PDF page; never invent one
    if not source["source_url"]:
        return {"status": "UNAVAILABLE", "kind": kind, "url": None, "page": page, "reason": "SOURCE_URL_MISSING"}
    return {"status": "AVAILABLE", "kind": kind, "url": source["source_url"], "page": page, "reason": None}



async def relation_detail(relation_id, graph_version_id, reader, lookup) -> dict:
    version = _version(graph_version_id)
    meta = await to_thread(_call, reader.ready_version, version)
    found = await to_thread(_call, reader.relation, version, relation_id)
    if found is None:
        raise GraphFailure(404, "RELATION_NOT_FOUND", "Quan hệ không thuộc phiên graph này.")
    rel = found["relation"]
    nodes = await to_thread(_call, reader.nodes, version, [found["subject_id"], found["object_id"]])
    evidence = _require_evidence(rel.get("evidence_json"))
    try:
        sources = await lookup([e["chunk_id"] for e in evidence])
    except Exception as exc:
        logger.warning("Graph viewer: source lookup failed: %s", exc)
        sources = {}
    endpoint = lambda i: {k: nodes.get(i, {}).get(k) for k in ("type", "label")} | {"id": i}
    return {
        "meta": meta,
        "relation": {
            "id": rel["relation_id"], "type": rel["relation_type"],
            "source": endpoint(found["subject_id"]), "target": endpoint(found["object_id"]),
            "attributes": json.loads(rel["attributes_json"]),
            "temporal": {k: rel.get(k) for k in ("as_of", "valid_from", "valid_to")},
            "review": {"status": rel.get("review_status", "APPROVED"), "reviewer": rel.get("reviewer"), "reviewed_at": rel.get("reviewed_at")},
            "extraction": {k: rel.get(k) for k in ("relation_id", "source_batch_id", "corpus_id", "index_version_id")},
        },
        "evidence": [{
            **e,
            "title": (sources.get(e["chunk_id"]) or {}).get("title"),
            "doc_type": (sources.get(e["chunk_id"]) or {}).get("doc_type"),
            "open": _open(sources.get(e["chunk_id"]), e["locator"]),
        } for e in evidence],
    }
