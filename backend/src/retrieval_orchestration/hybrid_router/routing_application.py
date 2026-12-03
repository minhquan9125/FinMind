"""Resolve the serving corpus and reporting coverage used by Hybrid Router."""
import re

from ...documents import routing_corpus_store


def serving_corpus(settings):
    """Use the same published corpus pointer as the authenticated chat."""
    configured = getattr(settings, 'research_corpus_version_id', None)
    if not configured:
        return None
    directory = getattr(settings, 'admin_ingestion_directory', None)
    if not directory:
        return configured
    return routing_corpus_store.read_serving_corpus(directory, configured)


async def coverage_periods(task, settings, get_pool):
    """Read real indexed reporting periods from the configured frozen corpus."""
    index_id = getattr(settings, "hybrid_router_index_id", None) or None
    corpus_id = serving_corpus(settings)
    if corpus_id:
        index_id = None  # the serving corpus identifies its own active index
    if not corpus_id or not task.params.get("companies"):
        return []
    document_type = task.params.get("doc_type") or (
        "ANNUAL_REPORT" if task.adapter == "GRAPH" else "FINANCIAL_STATEMENT"
    )
    rows = await routing_corpus_store.read_coverage_periods(
        get_pool(), index_id, corpus_id, task.params["companies"], [document_type]
    )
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


async def resolve_corpus_index(corpus_id, get_pool):
    return await routing_corpus_store.read_active_corpus_index(get_pool(), corpus_id)
