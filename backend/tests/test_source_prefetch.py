import asyncio
import copy
import uuid

import pytest

from src.documents.admin_ingestion import sha
from src.documents.admin_news_index import prepare
from src.documents.chunk_reconstruction import ReconstructionError
from src.documents.repository import resolve_result_rows
from src.documents.shared_source import envelope, read_envelope


def snapshot():
    article = dict(source='fireant', url='https://fireant.vn/bai-viet/cache/123',
                   title='FPT source', symbols=['FPT'],
                   content=' '.join('paragraph%d' % n for n in range(400)))
    body, pid, checksum, doc, chunks = prepare(dict(status='APPROVED', payload=article,
                                                   digest=sha(article), reviews=[]))
    raw = dict(payload_id=str(pid), source_uri=article['url'], sha256=checksum, payload=body)
    rows = [dict(locator_json=c.locator, content_hash=c.content_hash) for c in chunks]
    return raw, rows, chunks


class Conn:
    def __init__(self, raw): self.raw, self.calls = raw, []
    async def fetch(self, sql, *args):
        self.calls.append(sql)
        if 'GROUP BY source_uri' in sql:
            return [dict(source_uri=self.raw['source_uri'], copies=1)]
        assert 'payload_id=ANY' in sql and uuid.UUID(self.raw['payload_id']) in args[0]
        return [self.raw]
    async def fetchrow(self, *args):
        raise AssertionError('Full manifest must not reread the same article per chunk')


def test_manifest_batches_article_reads_but_checks_every_chunk():
    raw, rows, chunks = snapshot(); conn = Conn(raw)
    result = asyncio.run(resolve_result_rows(conn, rows, prefetch_sources=True))
    assert len(chunks) > 2 and [r['text'] for r in result] == [c.text for c in chunks]
    assert len(conn.calls) == 2
    rows[-1]['content_hash'] = '0' * 64
    with pytest.raises(ReconstructionError):
        asyncio.run(resolve_result_rows(Conn(raw), rows, prefetch_sources=True))


def test_prefetch_does_not_hide_modified_sources():
    raw, rows, _ = snapshot();raw['payload']['article']['content'] += ' changed'
    with pytest.raises(ReconstructionError, match='Snapshot changed'):
        asyncio.run(resolve_result_rows(Conn(raw), rows, prefetch_sources=True))


def test_prefetched_envelopes_retain_identity_hash_and_uri_uniqueness_checks():
    raw = envelope('finmind:source:test', {'source': 'pinned'})
    cache = {('raw-payload', raw['payload_id']): raw, ('raw-uri-count', raw['source_uri']): 1}
    assert asyncio.run(read_envelope(object(), raw['source_uri'], raw, cache)) == raw['payload']
    cache[('raw-uri-count', raw['source_uri'])] = 2
    with pytest.raises(ReconstructionError):
        asyncio.run(read_envelope(object(), raw['source_uri'], raw, cache))
    cache[('raw-uri-count', raw['source_uri'])] = 1
    changed = copy.deepcopy(raw);changed['payload']['source'] = 'tampered'
    cache[('raw-payload', raw['payload_id'])] = changed
    with pytest.raises(ReconstructionError):
        asyncio.run(read_envelope(object(), raw['source_uri'], raw, cache))
