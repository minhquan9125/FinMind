"""Use the published extractor contract with the workbook co-occurrence sentence."""
from src.sprint4_runtime.relation_extractor import extract_candidates


def test_fpt_and_cmg_cooccurrence_creates_no_business_edge():
    text = 'FPT và CMG là hai doanh nghiệp công nghệ.'
    document = 'doc:' + 'a' * 64
    version = 'b' * 64
    payload = {
        'schema_version': '2.0.0', 'corpus_id': 'qa-corpus', 'dataset_version': 'qa-v1',
        'documents': [{'document_id': document, 'document_version': version,
                       'source_sha256': 'a' * 64, 'extraction_sha256': version,
                       'source_path': 'qa.pdf', 'extraction_path': 'qa.json'}],
        'chunks': [{'document_id': document, 'document_version': version, 'chunk_id': 'p1:b1',
                    'text': text, 'locator': {'page': 1, 'block_id': 'p1:b1', 'bbox': [0, 0, 1, 1]}}],
        'entities': [], 'mentions': [], 'relations': [],
    }
    registry = [{'entity_id': 'company:' + ticker, 'entity_type': 'Company',
                 'canonical_name': ticker, 'aliases': [ticker], 'ticker_aliases': [ticker],
                 'identity_key': 'ticker:' + ticker, 'verified': True} for ticker in ('FPT', 'CMG')]
    result = extract_candidates(payload, registry)
    assert result['relations'] == []
    assert result['chunks'][0]['text'] == text
    assert result['chunks'][0]['locator']['page'] == 1
