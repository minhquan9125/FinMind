"""Graph/vector fixture oracles for the Sprint 4 evidence cases."""
from types import SimpleNamespace

from src.retrieval_orchestration.hybrid_router.evidence import consolidate


def evidence(chunk, source, *, company="FPT", period="2024", version="v1", page=5):
    return {
        "chunk_id": chunk, "source_id": source, "source_verified": True,
        "document_version": version, "company": company, "period": period,
        "locator": {"page": page}, "cosine": 0.99, "text": "Cùng thông tin trong nguồn test",
    }


def merge(graph, vector):
    def task(task_id, adapter):
        return SimpleNamespace(id=task_id, adapter=adapter, operation="search",
                               depends_on=None, params={"companies": ["FPT"], "periods": ["2024"]})

    tasks = [task("g1", "GRAPH"), task("v1", "CONTENT")]
    adapters = [graph, vector]
    results = [
        SimpleNamespace(task_id=t.id, adapter=t.adapter, status="OK",
                        reason_code="OK", provenance=f"QA/{t.adapter}", evidence=tuple(items))
        for t, items in zip(tasks, adapters)
    ]
    return consolidate(SimpleNamespace(tasks=tasks), results)


def test_two_independent_sources_for_the_same_claim_are_preserved():
    fixture_d1 = evidence("E1", "D1", page=5)
    fixture_d2 = evidence("E2", "D2", page=7)
    result = merge([fixture_d1], [fixture_d2])
    assert {row["branch"] for row in result["execution_trace"]} == {"GRAPH", "VECTOR"}
    assert len(result["evidence"]) == 2
    all_sources = [source for item in result["evidence"] for source in item["sources"]]
    assert {(source["source_id"], source["locator"]["page"]) for source in all_sources} == {("D1", 5), ("D2", 7)}
    assert {row["rank_method"] for row in result["evidence"]} == {"RRF_BY_BRANCH_RANK_K60"}


def test_dedupe_shared_evidence_keeps_both_provenances_and_scope():
    graph = [evidence("E2", "E2-graph"), evidence("E3", "E3")]
    vector = [evidence("E1", "E1"), evidence("E2", "E2-vector"),
              evidence("E4", "E4", company="VCB")]
    outcome = merge(graph, vector)
    assert [row["branch"] for row in outcome["execution_trace"]] == ["GRAPH", "VECTOR"]
    assert all(row["executed"] for row in outcome["execution_trace"])
    assert len(outcome["evidence"]) == 3
    shared = next(row for row in outcome["evidence"] if set(row["branches"]) == {"GRAPH", "VECTOR"})
    assert {source["source_id"] for source in shared["sources"]} == {"E2-graph", "E2-vector"}
    assert {row["reason_code"] for row in outcome["rejected_evidence"]} == {"EVIDENCE_OUT_OF_SCOPE"}
