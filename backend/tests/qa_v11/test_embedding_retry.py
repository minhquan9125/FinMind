"""Use the production batch function to retry only the failed chunk."""
from src.documents.batch_embeddings import EMBEDDING_DIM, embed_chunks


class ControlledEmbedder:
    def __init__(self):
        self.failed = True
        self.calls = []

    def embed_texts(self, texts):
        self.calls.append(tuple(texts))
        if self.failed and 'Nội dung C2' in texts:
            raise RuntimeError('qa transient model failure')
        return [[0.25] * EMBEDDING_DIM for _ in texts]


def test_failed_chunk_only_is_retried_after_model_recovers():
    chunks = [{'chunk_id': f'C{i}', 'text': f'Nội dung C{i}',
               'locator': {'page': i}} for i in (1, 2, 3)]
    embedder = ControlledEmbedder()
    first = embed_chunks(chunks, embedder, batch_size=3, max_retries=1)
    assert [item['chunk']['chunk_id'] for item in first.succeeded] == ['C1', 'C3']
    assert len(first.failed) == 1 and first.failed[0]['chunk_id'] == 'C2'
    assert first.failed[0]['retryable'] is True
    assert first.failed[0]['error']
    retained = {item['chunk']['chunk_id']: item for item in first.succeeded}
    embedder.failed = False
    before = len(embedder.calls)
    retry = embed_chunks([chunks[1]], embedder, batch_size=3, max_retries=1)
    assert retry.failed == []
    assert embedder.calls[before:] == [('Nội dung C2',)]
    assert [item['chunk']['chunk_id'] for item in retry.succeeded] == ['C2']
    assert all(len(item['embedding']) == EMBEDDING_DIM for item in retry.succeeded)
    combined = first.succeeded + retry.succeeded
    assert len(combined) == 3
    assert {item['chunk']['chunk_id'] for item in combined} == {'C1', 'C2', 'C3'}
    assert {item['chunk']['chunk_id']: item for item in combined if item['chunk']['chunk_id'] != 'C2'} == retained
