"""Serving-corpus check is reused briefly; failures and resolver-less retrievers are never cached."""
import asyncio
import uuid

import pytest

from src.documents.chunk_reconstruction import ReconstructionError
from src.retrieval_orchestration import live_research
from src.retrieval_orchestration.live_research import DenseEvidenceRetriever

CORPUS = str(uuid.uuid4())
MODEL = 'model@1'


def _ready(cid):
    return dict(corpus_version_id=cid, index_version_id=str(uuid.uuid4()), corpus_status='FROZEN',
                index_status='ACTIVE', embedding_model=MODEL)


def _retriever(monkeypatch, rows, resolver=True):
    calls = {'index': 0, 'resolver': 0}

    async def get_corpus_index(pool, cid):
        calls['index'] += 1
        return rows.pop(0) if rows else _ready(cid)

    def resolve():
        calls['resolver'] += 1
        return CORPUS

    monkeypatch.setattr(live_research.repository, 'get_corpus_index', get_corpus_index)
    r = DenseEvidenceRetriever(object(), object(), corpus_version_id=CORPUS, model_ref=MODEL,
                               corpus_resolver=resolve if resolver else None)
    return r, calls


def test_verified_corpus_is_reused_within_ttl(monkeypatch):
    r, calls = _retriever(monkeypatch, [])
    first = asyncio.run(r._corpus())
    first['corpus_status'] = 'MUTATED'          # callers cannot corrupt the cached copy
    second = asyncio.run(r._corpus())
    assert calls == {'index': 1, 'resolver': 1}
    assert second['corpus_status'] == 'FROZEN'


def test_cache_expires(monkeypatch):
    r, calls = _retriever(monkeypatch, [])
    asyncio.run(r._corpus())
    r.corpus_cache_seconds = 0
    asyncio.run(r._corpus())
    assert calls['index'] == 2


def test_not_ready_corpus_is_not_cached(monkeypatch):
    bad = dict(_ready(CORPUS), index_status='BUILDING')
    r, calls = _retriever(monkeypatch, [bad])
    with pytest.raises(ReconstructionError):
        asyncio.run(r._corpus())
    assert asyncio.run(r._corpus())['index_status'] == 'ACTIVE'
    assert calls['index'] == 2


def test_without_resolver_every_call_checks(monkeypatch):
    r, calls = _retriever(monkeypatch, [], resolver=False)
    asyncio.run(r._corpus())
    asyncio.run(r._corpus())
    assert calls['index'] == 2 and r.corpus_cache_seconds == 0


def test_known_serving_pointer_allows_the_long_ttl_and_a_publish_drops_the_cache(monkeypatch):
    from src.documents.shared_serving import shared_pointer
    pointer = shared_pointer()
    previous = pointer.get()
    try:
        pointer.set(CORPUS, 'index-a')
        r, calls = _retriever(monkeypatch, [])
        asyncio.run(r._corpus())
        r._corpus_cache = (r._corpus_cache[0] - 60,) + r._corpus_cache[1:]   # 60 s old: beyond 15, within 120
        asyncio.run(r._corpus())
        assert calls['index'] == 1
        pointer.set(CORPUS, 'index-b')                                        # published elsewhere
        asyncio.run(r._corpus())
        assert calls['index'] == 2
    finally:
        pointer.set(**{'corpus_id': previous['corpus_id'], 'index_id': previous['index_id']}) if previous else pointer.clear()


def test_unknown_serving_pointer_keeps_the_short_ttl(monkeypatch):
    from src.documents.shared_serving import shared_pointer
    pointer = shared_pointer()
    previous = pointer.get()
    pointer.clear()
    try:
        r, calls = _retriever(monkeypatch, [])
        asyncio.run(r._corpus())
        r._corpus_cache = (r._corpus_cache[0] - 20,) + r._corpus_cache[1:]
        asyncio.run(r._corpus())
        assert calls['index'] == 2
    finally:
        if previous: pointer.set(previous['corpus_id'], previous['index_id'])
