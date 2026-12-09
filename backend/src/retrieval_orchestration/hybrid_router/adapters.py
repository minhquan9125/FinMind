"""Deterministic mock adapters for the experimental hybrid router.

Nothing in this module calls a database or network.  Every returned item is
explicitly marked as synthetic fixture data so it cannot be confused with
LIVE evidence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Literal, Protocol

from .schemas import RouterTask


AdapterStatus = Literal[
    "OK", "NO_DATA", "INSUFFICIENT_EVIDENCE", "SYSTEM_UNAVAILABLE"
]


@dataclass(frozen=True)
class AdapterResult:
    task_id: str
    adapter: Literal["GRAPH", "CONTENT"]
    status: AdapterStatus
    reason_code: str
    evidence: tuple[dict[str, Any], ...] = ()
    data: tuple[dict[str, Any], ...] = ()
    provenance: Literal["MOCK/FIXTURE", "LIVE/VECTOR", "LIVE/GRAPH"] = "MOCK/FIXTURE"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RouterAdapter(Protocol):
    calls: list[dict[str, Any]]

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult: ...


@dataclass
class UnavailableAdapter:
    """Fail closed when a LIVE dependency is missing; never return fixture facts."""

    adapter: Literal["GRAPH", "CONTENT"]
    reason_code: str
    calls: list[dict[str, Any]] = field(default_factory=list, init=False)

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult:
        self.calls.append({"task_id": task.id, "operation": task.operation})
        return AdapterResult(
            task.id, self.adapter, "SYSTEM_UNAVAILABLE", self.reason_code,
            provenance="LIVE/GRAPH" if self.adapter == "GRAPH" else "LIVE/VECTOR",
        )


@dataclass
class _MockAdapterBase:
    calls: list[dict[str, Any]] = field(default_factory=list, init=False)

    def _record(
        self, task: RouterTask, dependency: AdapterResult | None
    ) -> None:
        self.calls.append(
            {
                "task_id": task.id,
                "operation": task.operation,
                "params": dict(task.params),
                "dependency_task_id": dependency.task_id if dependency else None,
                "provenance": "MOCK/FIXTURE",
            }
        )


class MockGraphAdapter(_MockAdapterBase):
    """Graph fixture with explicit G02/G04/G05 failure scenarios."""

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult:
        if task.adapter != "GRAPH":
            raise ValueError("MockGraphAdapter only accepts GRAPH tasks")
        self._record(task, dependency)
        scenario = str(task.params.get("fixture_case", "G01")).upper()
        if scenario in {"G02", "B02"}:
            return AdapterResult(task.id, "GRAPH", "NO_DATA", "MOCK_GRAPH_NO_DATA")
        if scenario == "G04":
            return AdapterResult(
                task.id,
                "GRAPH",
                "INSUFFICIENT_EVIDENCE",
                "MOCK_SOURCE_ID_MISSING",
                data=({"company_id": "MOCK-SUB-01", "name": "Công ty con minh họa"},),
            )
        if scenario == "G05":
            return AdapterResult(
                task.id, "GRAPH", "SYSTEM_UNAVAILABLE", "MOCK_GRAPH_TIMEOUT"
            )
        if scenario == "G06":
            return AdapterResult(
                task.id,
                "GRAPH",
                "INSUFFICIENT_EVIDENCE",
                "MOCK_RELATION_OUTSIDE_EFFECTIVE_PERIOD",
            )
        company = (task.params.get("companies") or ["UNKNOWN"])[0]
        relation = {
            "parent_company": company,
            "company_id": f"MOCK-{company}-SUB-01",
            "name": f"Công ty con minh họa của {company}",
            "source_id": f"MOCK-SOURCE-{company}-REL-01",
        }
        return AdapterResult(
            task.id,
            "GRAPH",
            "OK",
            "MOCK_GRAPH_OK",
            evidence=(
                {
                    "source_id": relation["source_id"],
                    "source_verified": True,
                    "label": "MOCK/FIXTURE",
                },
            ),
            data=(relation,),
        )


class MockContentAdapter(_MockAdapterBase):
    """Content fixture with explicit V04/V05 failure scenarios."""

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult:
        if task.adapter not in {"CONTENT", "VECTOR"}:
            raise ValueError("MockContentAdapter only accepts content tasks")
        self._record(task, dependency)
        scenario = str(task.params.get("fixture_case", "V01")).upper()
        if scenario == "V04":
            return AdapterResult(task.id, "CONTENT", "NO_DATA", "MOCK_CONTENT_NO_DATA")
        if scenario == "V05":
            return AdapterResult(
                task.id,
                "CONTENT",
                "INSUFFICIENT_EVIDENCE",
                "MOCK_SOURCE_ID_OR_HASH_MISSING",
                data=({"value": 100, "unit": "MOCK_UNIT"},),
            )
        if scenario == "B03":
            return AdapterResult(
                task.id,
                "CONTENT",
                "INSUFFICIENT_EVIDENCE",
                "MOCK_PARTIAL_COVERAGE",
                data=({"coverage": "PARTIAL", "missing_companies": ["MOCK-SUB-02"]},),
            )
        if scenario == "B04":
            return AdapterResult(
                task.id,
                "CONTENT",
                "INSUFFICIENT_EVIDENCE",
                "MOCK_DATASET_VERSION_MISMATCH",
            )
        if scenario == "B05":
            return AdapterResult(
                task.id, "CONTENT", "SYSTEM_UNAVAILABLE", "MOCK_CONTENT_TIMEOUT"
            )
        companies = list(task.params.get("companies") or [])
        if dependency is not None:
            companies = [str(row["company_id"]) for row in dependency.data]
        rows = tuple(
            {
                "company": company,
                "periods": list(task.params.get("periods") or []),
                "metric_code": task.params.get("metric_code"),
                "value": 100,
                "unit": "MOCK_UNIT",
            }
            for company in companies
        )
        evidence = tuple(
            {
                "source_id": f"MOCK-SOURCE-{index + 1}",
                "source_hash": f"MOCK-HASH-{index + 1}",
                "source_verified": True,
                "label": "MOCK/FIXTURE",
            }
            for index, _ in enumerate(rows)
        )
        return AdapterResult(
            task.id, "CONTENT", "OK", "MOCK_CONTENT_OK", evidence=evidence, data=rows
        )


class LiveContentAdapter:
    """Live content adapter: wraps HybridRetriever for real vector+BM25 retrieval.

    execute() is called from a worker thread (via asyncio.to_thread). It schedules
    the async search coroutine onto the main event loop via run_coroutine_threadsafe.
    """

    TIMEOUT_SECONDS = 30

    def __init__(
        self,
        search_fn,  # async callable: (question, company, period, top_k) -> dict
        event_loop,  # asyncio.AbstractEventLoop - main event loop
        *,
        top_k: int | None = None,
        scope_search_fn=None,
        price_search_fn=None,
    ) -> None:
        self._search_fn = search_fn
        self._loop = event_loop
        self._top_k = top_k
        self._scope_search_fn = scope_search_fn
        self._price_search_fn = price_search_fn
        self.calls: list[dict] = []

    def _effective_top_k(self) -> int:
        if self._top_k is not None:
            return self._top_k
        try:
            from ...documents.retrieval_runtime import runtime_retrieval_config
            return int(runtime_retrieval_config()["values"]["vector_top_k"])
        except Exception:
            return 5

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult:
        if task.adapter not in {"CONTENT", "VECTOR"}:
            raise ValueError("LiveContentAdapter only accepts content tasks")
        companies = list(task.params.get("companies") or [])
        if dependency is not None:
            companies = [str(row.get("company_id", row.get("company", ""))) for row in dependency.data]
        periods = list(task.params.get("periods") or [])
        company = companies[0] if len(companies) == 1 else None
        period = periods[0] if len(periods) == 1 else None
        # Forecast horizons and partial dates belong in the original question,
        # not in a corpus filter that accepts only YYYY / YYYY-Q[1-4].
        if not re.fullmatch(r"\d{4}(?:-Q[1-4]|-\d{2}-\d{2})?", period or ""):
            period = None
        question = task.params.get("retrieval_question") or task.params.get("question") or " ".join(filter(None, [
            task.params.get("metric_code"),
            company,
            period,
        ])) or "thong tin tai chinh"

        reporting_entity = task.params.get("reporting_entity")
        if task.operation == "find_price" and self._price_search_fn is None:
            return AdapterResult(task.id, "CONTENT", "SYSTEM_UNAVAILABLE", "PRICE_NOT_READY", provenance="LIVE/VECTOR")
        if reporting_entity and self._scope_search_fn is None:
            return AdapterResult(task.id, "CONTENT", "SYSTEM_UNAVAILABLE",
                                 "CONTENT_REPORTING_SCOPE_UNSUPPORTED", provenance="LIVE/VECTOR")

        self.calls.append({
            "task_id": task.id,
            "operation": task.operation,
            "company": company,
            "period": period,
            "question": question,
        })

        try:
            import asyncio
            top_k = self._effective_top_k()
            extra = {"doc_type": task.params["doc_type"]} if task.params.get("doc_type") else {}
            if task.operation == "find_price":
                search = self._price_search_fn(question, company, period)
            elif self._scope_search_fn:
                search = self._scope_search_fn(question, company, period, top_k,
                    reporting_entity=reporting_entity, measure_basis=task.params.get("measure_basis"), **extra)
            else:
                search = self._search_fn(question, company, period, top_k)
            future = asyncio.run_coroutine_threadsafe(
                search,
                self._loop,
            )
            result = future.result(timeout=self.TIMEOUT_SECONDS)
        except TimeoutError:
            return AdapterResult(
                task.id, "CONTENT", "SYSTEM_UNAVAILABLE", "CONTENT_TIMEOUT",
                provenance="LIVE/VECTOR",
            )
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code in {"CACHE_BUILD_REQUIRED", "CACHE_STALE", "INDEX_NOT_FOUND", "INDEX_NOT_ACTIVE", "CORPUS_NOT_READY"}:
                return AdapterResult(task.id, "CONTENT", "SYSTEM_UNAVAILABLE", f"RETRIEVER_{code}", provenance="LIVE/VECTOR")
            if code in {"SOURCE_UNAVAILABLE", "HASH_MISMATCH", "SOURCE_CHANGED"}:
                return AdapterResult(task.id, "CONTENT", "INSUFFICIENT_EVIDENCE", f"RETRIEVER_{code}", provenance="LIVE/VECTOR")
            return AdapterResult(task.id, "CONTENT", "SYSTEM_UNAVAILABLE", "CONTENT_ERROR", provenance="LIVE/VECTOR")

        if task.operation == "find_price":
            sources = result.get("sources") or []
            return AdapterResult(task.id, "CONTENT", "OK" if sources else "NO_DATA",
                "PRICE_OK" if sources else "PRICE_NO_RESULTS", data=(result.get("data", {}),) if sources else (),
                evidence=tuple({**s, "source_id": s.get("price_id"), "source_verified": True, "label": "LIVE/VECTOR"} for s in sources),
                provenance="LIVE/VECTOR")
        hits = result.get("results") or []
        if not hits:
            return AdapterResult(task.id, "CONTENT", "NO_DATA", "CONTENT_NO_RESULTS", provenance="LIVE/VECTOR")

        data = tuple(
            {
                "chunk_id": hit.get("chunk_id"),
                "document_id": hit.get("document_id"),
                "document_version": hit.get("document_version"),
                "title": hit.get("title"),
                "text": hit.get("text", "")[:500],  # truncate for safety
                "rrf_score": hit.get("rrf_score"),
                "company": hit.get("company") if "company" in (hit.get("locator") or {}) else company,
                "period": hit.get("period"),
            }
            for hit in hits
        )
        evidence = tuple(
            {
                "source_id": hit.get("chunk_id"),
                "content_hash": hit.get("content_hash"),
                "chunk_id": hit.get("chunk_id"),
                "document_id": hit.get("document_id"),
                "source_sha256": hit.get("source_sha256"),
                "corpus_version_id": result.get("corpus_version_id"),
                "company": hit.get("company") or (hit.get("locator") or {}).get("symbol") or company,
                "period": hit.get("period") or period,
                "source_verified": True,
                "label": "LIVE/VECTOR",
                "index_version_id": result.get("index_version_id"),
            }
            for hit in hits
        )
        return AdapterResult(
            task.id, "CONTENT", "OK", "CONTENT_OK",
            evidence=evidence, data=data, provenance="LIVE/VECTOR",
        )


class LiveGraphAdapter:
    """Live graph adapter: wraps GraphStore for Neo4j financial observations.

    Relationship operations read approved Sprint 4 edges through WBS09
    RelationRetrieval, only from READY graph versions. Without a retriever or
    configured versions they return SYSTEM_UNAVAILABLE /
    GRAPH_RELATIONSHIPS_NOT_INDEXED, as before.
    """

    RELATIONSHIP_OPS = {
        "find_relationships", "resolve_event_entities", "expand_market_context",
        "find_subsidiaries",
    }
    TIMEOUT_SECONDS = 15
    # WBS09: operation -> (relation types, hops). None = every approved type.
    RELATION_PLAN = {
        "find_relationships": (None, 1),
        "find_subsidiaries": (("HAS_SUBSIDIARY",), 1),
        "resolve_event_entities": (("INVOLVES",), 1),
        "expand_market_context": (None, 2),
    }

    def __init__(self, store, relations=None, graph_version_ids=(), tickers=None) -> None:
        # relations: RelationRetrieval; tickers: {"TCB": "CMP-..."} from the company registry.
        self._store = store
        self._relations = relations
        self._versions = tuple(graph_version_ids)
        self._tickers = dict(tickers or {})
        self.calls: list[dict] = []

    def execute(
        self, task: RouterTask, *, dependency: AdapterResult | None = None
    ) -> AdapterResult:
        if task.adapter != "GRAPH":
            raise ValueError("LiveGraphAdapter only accepts GRAPH tasks")

        self.calls.append({"task_id": task.id, "operation": task.operation})

        if task.operation in self.RELATIONSHIP_OPS:
            if self._relations is None or not self._versions:
                return AdapterResult(
                    task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                    "GRAPH_RELATIONSHIPS_NOT_INDEXED",
                    provenance="LIVE/GRAPH",
                )
            return self._relationships(task)

        # find_observations: read financial metrics from Neo4j
        companies = list(task.params.get("companies") or [])
        periods = list(task.params.get("periods") or [])
        metric_code = task.params.get("metric_code")
        if not companies or not periods:
            return AdapterResult(
                task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                "GRAPH_MISSING_SCOPE", provenance="LIVE/GRAPH",
            )

        symbol = companies[0]
        raw_period = periods[0]
        # Convert period format: "2025" -> "2025-YEAR", "2025-Q2" -> "2025-Q2"
        if len(raw_period) == 4 and raw_period.isdigit():
            period_label = f"{raw_period}-YEAR"
        elif raw_period.startswith("20") and "-Q" in raw_period:
            period_label = raw_period
        else:
            return AdapterResult(
                task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                "GRAPH_UNSUPPORTED_PERIOD_FORMAT", provenance="LIVE/GRAPH",
            )

        try:
            rows = self._store.get_observations(
                symbol=symbol,
                period_label=period_label,
                section="balance_sheet",
                code=metric_code,
                limit=50,
            )
        except Exception as exc:
            code = getattr(exc, "code", str(exc))
            return AdapterResult(
                task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                f"GRAPH_ERROR_{code}", provenance="LIVE/GRAPH",
            )

        if not rows:
            return AdapterResult(
                task.id, "GRAPH", "NO_DATA", "GRAPH_NO_OBSERVATIONS",
                provenance="LIVE/GRAPH",
            )

        data = tuple(
            {
                "symbol": symbol,
                "period": period_label,
                "code": row.get("code"),
                "value": row.get("value"),
                "basis": row.get("basis"),
                "dataset_id": row.get("dataset_id"),
                "dataset_version": row.get("dataset_version"),
            }
            for row in rows
        )
        evidence = tuple(
            {
                "source_id": f"{row.get('dataset_id')}:{row.get('code')}",
                "json_pointer": row.get("json_pointer"),
                "source_file": row.get("source_file"),
                "dataset_version": row.get("dataset_version"),
                "checksum": row.get("checksum"),
                "source_verified": True,
                "label": "LIVE/GRAPH",
            }
            for row in rows
        )
        return AdapterResult(
            task.id, "GRAPH", "OK", "GRAPH_OBSERVATIONS_OK",
            evidence=evidence, data=data, provenance="LIVE/GRAPH",
        )

    def _relationships(self, task: RouterTask) -> AdapterResult:
        companies = [str(c).upper() for c in task.params.get("companies") or []]
        entity_ids = [self._tickers[c] for c in companies if c in self._tickers]
        if not entity_ids:
            return AdapterResult(task.id, "GRAPH", "NO_DATA", "GRAPH_ENTITY_UNRESOLVED",
                                 provenance="LIVE/GRAPH")
        start, end = _period_window(task.params.get("periods") or [])
        types, hops = self.RELATION_PLAN.get(task.operation, (None, 1))
        if task.params.get("relation_types"):
            types = tuple(task.params["relation_types"])
        try:
            try:
                from ...documents.retrieval_runtime import runtime_retrieval_config
                graph_limit = int(runtime_retrieval_config()["values"]["graph_relation_limit"])
            except Exception:
                graph_limit = 50
            paths = self._relations.query(entity_ids, graph_version_ids=self._versions,
                                          relation_types=types, start=start, end=end,
                                          hops=hops, limit=graph_limit)
        except ValueError:
            return AdapterResult(task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                                 "GRAPH_UNSUPPORTED_SCOPE", provenance="LIVE/GRAPH")
        except Exception as exc:  # driver timeout/unavailable must not break routing
            return AdapterResult(task.id, "GRAPH", "SYSTEM_UNAVAILABLE",
                                 f"GRAPH_ERROR_{type(exc).__name__}", provenance="LIVE/GRAPH")
        if task.params.get("position_code") or task.params.get("event_type"):
            from .decision_engine import personnel_filters, _normalize, position_matches
            filtered = []
            for path in paths:
                edges = path.get("relations") or []
                def matches(edge):
                    attrs = edge.get("attributes") or {}
                    role = attrs.get("position_code") or personnel_filters(_normalize(attrs.get("position", ""))).get("position_code")
                    event = attrs.get("event_type") or attrs.get("proposed_stage") or {
                        "APPOINTS": "APPOINTED", "DISMISSES": "DISMISSED"}.get(edge.get("relation_type"))
                    return (position_matches(attrs.get('position'), task.params.get('position_code'), role)
                            and (not task.params.get("event_type") or event == task.params["event_type"]))
                if edges and all(matches(edge) for edge in edges):
                    filtered.append(path)
            paths = filtered
        if not paths:
            return AdapterResult(task.id, "GRAPH", "NO_DATA", "GRAPH_NO_RELATIONS",
                                 provenance="LIVE/GRAPH")
        # Only IDs explicitly mapped by the trusted company registry become tickers.
        inverse = {}
        for ticker, entity_id in self._tickers.items():
            inverse.setdefault(entity_id, []).append(ticker)
        mapped = []
        for path in paths:
            related = set()
            for edge in path.get("relations") or []:
                if edge.get("subject_id") in entity_ids and edge.get("relation_type") in {
                        "HAS_SUBSIDIARY", "HAS_ASSOCIATE", "OWNS_SHARES", "COOPERATES_WITH"}:
                    related.add(edge.get("object_id"))
                elif edge.get("object_id") in entity_ids and edge.get("relation_type") == "COOPERATES_WITH":
                    related.add(edge.get("subject_id"))
            resolved = [ts[0] for ident in sorted(related) if len(ts := inverse.get(ident, [])) == 1]
            if task.params.get("company_scope_policy") != "RELATED_COMPANIES":
                resolved = companies or resolved
            mapped.append({**path, "resolved_companies": resolved})
        paths = mapped
        edges = {e["relation_id"]: (p["graph_version_id"], e) for p in paths for e in p["relations"]}
        evidence = tuple(
            {"source_id": f"{e['relation_id']}:{i}", "document_id": src["document_id"],
             "chunk_id": src["chunk_id"], "document_version": src["document_version"],
             "locator": src["locator"], "quote": src["quote"], "graph_version_id": version,
             "source_verified": True, "label": "LIVE/GRAPH"}
            for version, e in edges.values() for i, src in enumerate(e["evidence"])
        )
        return AdapterResult(task.id, "GRAPH", "OK", "GRAPH_RELATIONS_OK", evidence=evidence,
                             data=tuple(paths), provenance="LIVE/GRAPH")


def _period_window(periods: list[str]) -> tuple[str | None, str | None]:
    """'2025' -> whole year, '2025-Q2' -> that quarter; several periods -> their span."""
    bounds = []
    for period in periods:
        match = re.fullmatch(r"(\d{4})(?:-Q([1-4]))?", str(period))
        if not match:
            continue
        year, quarter = int(match[1]), match[2]
        if quarter:
            q = int(quarter)
            bounds.append((f"{year}-{3 * q - 2:02d}-01",
                           f"{year}-{3 * q:02d}-{'31' if q in (1, 4) else '30'}"))
        else:
            bounds.append((f"{year}-01-01", f"{year}-12-31"))
    if not bounds:
        return None, None
    return min(b[0] for b in bounds), max(b[1] for b in bounds)
