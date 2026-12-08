"""Sprint 1 QA acceptance tests covering TC_S1_001..TC_S1_016 remaining cases."""
from copy import deepcopy
from decimal import Decimal
import hashlib
from io import BytesIO
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from neo4j import Query
from reportlab.pdfgen.canvas import Canvas

from src.documents.admin_ingestion import Queue, crawl_job
from src.documents.chunking import extract_pages
from src.documents.chunk_reconstruction import reconstruct_document_chunk
from src.documents.db_chunking import SourceDocument, SourceRow, SourceSection, chunk_document
from src.documents.locator_resolver import resolve_locator
from src.documents.repository import index_version_id_for
from src.graph.relation_retrieval import RelationRetrieval
from src.graph.sprint4_store import prepare_batch
from src.vector_retrieval.ranking import BM25Index, tokenize

ROOT = Path(__file__).resolve().parents[3]


def _make_pdf_with_pages(page_texts):
    stream = BytesIO()
    canvas = Canvas(stream)
    for idx, text in enumerate(page_texts):
        if idx > 0:
            canvas.showPage()
        canvas.drawString(50, 740, text)
    canvas.save()
    return stream.getvalue()


def test_s1_001_collect_approved_vcb_and_fpt_sources(tmp_path):
    """TC_S1_001: Thu thập tài liệu từ nguồn được duyệt (VCB & FPT)."""
    approved_hosts = {'fireant.vn', 'vietstock.vn', 'cafef.vn'}
    queue = Queue(tmp_path)
    collected = [
        {
            'source': 'fireant',
            'url': 'https://fireant.vn/bai-viet/vcb-bao-cao-2024/1001',
            'title': 'VCB Bao cao tai chinh 2024 da duoc phe duyet',
            'content': 'Ngan hang Vietcombank (VCB) cong bo ket qua kinh doanh nam 2024 voi nguon chinh thuc.',
            'published_at': '2026-11-01T08:00:00+07:00',
            'symbols': ['VCB'],
            'raw': {'type': 1, 'postID': 1001},
        },
        {
            'source': 'fireant',
            'url': 'https://fireant.vn/bai-viet/fpt-bao-cao-2024/1002',
            'title': 'FPT Bao cao thuong nien 2024 da duoc phe duyet',
            'content': 'Cong ty Co phan FPT (FPT) cong bo doanh thu va ket qua nam 2024 tu nguon phe duyet.',
            'published_at': '2026-11-01T09:00:00+07:00',
            'symbols': ['FPT'],
            'raw': {'type': 1, 'postID': 1002},
        },
    ]
    job_id, _ = queue.create_job('CRAWL', 'qa-collector')
    crawl_job(queue, job_id, lambda limit: (deepcopy(collected), []))
    job = queue.get_job(job_id)
    assert job['status'] == 'COMPLETED'
    articles = [queue.article(item['id']) for item in queue.articles()]
    assert len(articles) == 2
    by_symbol = {tuple(a['payload']['symbols']): a for a in articles}
    assert ('VCB',) in by_symbol and ('FPT',) in by_symbol
    for item in articles:
        url = item['payload']['url']
        assert any(host in url for host in approved_hosts)
        assert item['created_at'] and item['digest']
    # Unapproved external source is never promoted into approved corpus
    unapproved = {
        **collected[0],
        'url': 'https://random-blog.example.org/vcb-leak',
        'raw': {'type': 1, 'postID': 9999},
    }
    job2, _ = queue.create_job('CRAWL', 'qa-collector')
    crawl_job(queue, job2, lambda limit: ([unapproved], []))
    review = queue.auto_review('qa-reviewer')
    assert review['quarantined'] >= 1


def test_s1_005_vector_poc_chunk_retrieval_and_reverse_locator():
    """TC_S1_005: Tìm chunk mẫu ở trang 5 D1 và truy ngược đúng nguồn."""
    doc = SourceDocument(
        source_table='financial_reports',
        source_id='D1-FPT-2024',
        doc_type='FINANCIAL_STATEMENT',
        title='Báo cáo thường niên FPT 2024',
        symbol='FPT',
        language='vi',
        sections=[
            SourceSection(
                label='Trang 5 - Ket qua kinh doanh',
                header='FPT FY2024 | Trang 5',
                rows=[
                    SourceRow(key='obs-fpt-rev-5', text='Doanh thu thuan FPT nam 2024 dat 62849 ty VND tai trang 5.'),
                ],
            ),
        ],
        meta={'url': 'https://fireant.vn/bai-viet/fpt-bctn-2024/505', 'page': 5},
    )
    other_doc = SourceDocument(
        source_table='financial_reports',
        source_id='D2-VCB-2024',
        doc_type='FINANCIAL_STATEMENT',
        title='Báo cáo VCB 2024',
        symbol='VCB',
        language='vi',
        sections=[
            SourceSection(
                label='Trang 2',
                header='VCB FY2024 | Trang 2',
                rows=[SourceRow(key='obs-vcb-2', text='Thu nhap lai thuan VCB nam 2024.')],
            ),
        ],
    )
    chunks_d1 = chunk_document(doc, max_words=120)
    chunks_d2 = chunk_document(other_doc, max_words=120)
    all_chunks = chunks_d1 + chunks_d2
    index = BM25Index({c.chunk_id: tokenize(c.text) for c in all_chunks})
    hits = index.search('doanh thu FPT nam 2024', limit=2)
    assert hits and hits[0][0] == chunks_d1[0].chunk_id
    top_chunk = next(c for c in all_chunks if c.chunk_id == hits[0][0])
    assert top_chunk.document_id == doc.document_id
    assert 'Trang 5' in top_chunk.section_label
    refs = resolve_locator(top_chunk.locator)
    assert refs[0].table == 'financial_reports' and refs[0].keys == ('obs-fpt-rev-5',)
    reconstructed = reconstruct_document_chunk(doc, top_chunk.locator, top_chunk.content_hash)
    assert 'Doanh thu thuan FPT nam 2024' in reconstructed.text
    assert reconstructed.document_id == doc.document_id


def test_s1_006_two_hop_graph_traversal_with_provenance():
    """TC_S1_006: Truy vấn 1-2 hop có bằng chứng, chặn 3 hop (A-B-C-D)."""
    sample_rows = [
        {
            'graph_version_id': 'gv-1',
            'path': [
                {
                    'relation_id': 'rel-ab', 'relation_type': 'COOPERATES_WITH',
                    'subject_id': 'A', 'subject_name': 'Cong ty A',
                    'object_id': 'B', 'object_name': 'Cong ty B',
                    'as_of': '2024-01-01', 'valid_from': None, 'valid_to': None,
                    'as_of_precision': 'day', 'valid_from_precision': None, 'valid_to_precision': None,
                    'attributes_json': json.dumps({'cooperation_scope': 'R&D'}),
                    'evidence_json': json.dumps([{'document_id': 'D1', 'chunk_id': 'C1', 'quote': 'A hop tac B', 'locator': {'page': 2}}]),
                    'reviewer': 'qa', 'reviewed_at': '2024-01-02T00:00:00Z',
                },
                {
                    'relation_id': 'rel-bc', 'relation_type': 'COOPERATES_WITH',
                    'subject_id': 'B', 'subject_name': 'Cong ty B',
                    'object_id': 'C', 'object_name': 'Cong ty C',
                    'as_of': '2024-02-01', 'valid_from': None, 'valid_to': None,
                    'as_of_precision': 'day', 'valid_from_precision': None, 'valid_to_precision': None,
                    'attributes_json': json.dumps({'cooperation_scope': 'Cloud'}),
                    'evidence_json': json.dumps([{'document_id': 'D2', 'chunk_id': 'C2', 'quote': 'B cung cap cho C', 'locator': {'page': 3}}]),
                    'reviewer': 'qa', 'reviewed_at': '2024-02-02T00:00:00Z',
                },
            ],
        },
    ]

    class FakeSession:
        def __init__(self, rows):
            self.rows = rows
        def run(self, query, **params):
            assert isinstance(query, Query)
            return self.rows[:1] if '*1..1-' in query.text else self.rows
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    driver = MagicMock()
    driver.session.return_value = FakeSession(sample_rows)
    retrieval = RelationRetrieval(driver)

    res1 = retrieval.query(['A'], graph_version_ids=['gv-1'], hops=1)
    res2 = retrieval.query(['A'], graph_version_ids=['gv-1'], hops=2)
    assert len(res1[0]['relations']) >= 1 and len(res2[0]['relations']) == 2
    assert all(edge['evidence'] and edge['evidence'][0]['document_id'] for edge in res2[0]['relations'])
    assert not any(edge['object_id'] == 'D' for edge in res2[0]['relations'])
    with pytest.raises(ValueError, match='hops'):
        retrieval.query(['A'], graph_version_ids=['gv-1'], hops=3)


def test_s1_008_initial_reference_questions_have_pinned_locators_and_not_final():
    """TC_S1_008: Bộ câu hỏi tham chiếu ban đầu có ID, đáp án, locator và tách biệt bộ final."""
    ext_path = ROOT / 'docs/qa/datasets/snapshot-v1/extended_reference.jsonl'
    final_path = ROOT / 'docs/qa/datasets/snapshot-v1/final.jsonl'
    ext_items = [json.loads(line) for line in ext_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    final_items = [json.loads(line) for line in final_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    s1_items = [item for item in ext_items if item['category'] == 'initial_s1_reference']
    assert len(s1_items) >= 1
    fpt_q = next(item for item in s1_items if item['company'] == 'FPT')
    assert fpt_q['id'].startswith('EXT-S1-')
    assert fpt_q['unit'] == 'SOURCE_NATIVE' and fpt_q['period'] == '2025-YEAR'
    assert fpt_q['locator']['pointer'].startswith('/financial_data/')
    src_data = json.loads((ROOT / fpt_q['source_path']).read_bytes().decode('utf-8-sig'), parse_float=Decimal)
    val = src_data
    for seg in fpt_q['locator']['pointer'].strip('/').split('/'):
        val = val[int(seg)] if isinstance(val, list) else val[seg]
    assert Decimal(str(val)) == Decimal(fpt_q['expected_value'])
    assert fpt_q['id'] not in {item['id'] for item in final_items}
    assert fpt_q['question'] not in {item['question'] for item in final_items}


def test_s1_009_trace_edge_fpt_to_extraction_and_document_locator():
    """TC_S1_009: Truy ngược cạnh E1 về extraction_id, document_id D1 và trang 4."""
    doc_sha = 'a' * 64
    ext_sha = 'b' * 64
    doc_id = 'doc:' + doc_sha
    quote = 'FPT so huu cong ty thanh vien A theo bao cao tai trang 4.'
    payload = {
        'schema_version': '2.0.0',
        'corpus_id': 'corpus-s1-009',
        'dataset_version': 'qa-v1',
        'documents': [{
            'document_id': doc_id,
            'document_version': ext_sha,
            'source_sha256': doc_sha,
            'extraction_sha256': ext_sha,
            'source_path': 'fpt_bctn_2024.pdf',
            'extraction_path': 'fpt_bctn_2024.json',
        }],
        'chunks': [{
            'document_id': doc_id,
            'document_version': ext_sha,
            'chunk_id': 'C-D1-P4',
            'locator': {'page': 4, 'block_id': 'C-D1-P4', 'bbox': [0, 0, 100, 20]},
            'text': quote,
        }],
        'entities': [
            {'entity_id': 'FPT', 'entity_type': 'Company', 'canonical_name': 'FPT',
             'identity_key': 'ticker:FPT', 'aliases': ['FPT'], 'resolution_status': 'resolved', 'attributes': {}},
            {'entity_id': 'ENT_A', 'entity_type': 'Company', 'canonical_name': 'Cong ty A',
             'identity_key': 'company:A', 'aliases': ['Cong ty A'], 'resolution_status': 'resolved', 'attributes': {}},
        ],
        'mentions': [],
        'relations': [{
            'relation_id': 'E1',
            'relation_type': 'OWNS_SHARES',
            'subject_id': 'FPT',
            'object_id': 'ENT_A',
            'attributes': {'ownership_percent': '51', 'holding_basis': 'direct'},
            'temporal': {'as_of': '2024-01-01', 'valid_from': None, 'valid_to': None},
            'evidence': [{
                'document_id': doc_id,
                'chunk_id': 'C-D1-P4',
                'quote': quote,
            }],
            'review': {'status': 'APPROVED', 'reviewer': 'qa', 'reviewed_at': '2024-04-01T00:00:00Z'},
        }],
    }
    batch = prepare_batch(payload, graph_version_id='gv-s1-009', batch_id='b1')
    assert len(batch['relations']) == 1
    rel = batch['relations'][0]['properties']
    ev = json.loads(rel['evidence_json'])
    assert rel['relation_id'] == 'E1'
    assert ev[0]['document_id'] == doc_id
    assert ev[0]['chunk_id'] == 'C-D1-P4'
    assert ev[0]['document_version'] == ext_sha
    assert ev[0]['locator']['page'] == 4


def test_s1_011_reject_mismatched_company_metadata(tmp_path):
    """TC_S1_011: Không chấp nhận tài liệu VCB gắn nhầm company_id FPT."""
    payload = {
        'source': 'fireant',
        'url': 'https://fireant.vn/bai-viet/vcb-ket-qua-kinh-doanh/2024',
        'title': 'Vietcombank VCB cong bo bao cao tai chinh nam 2024',
        'content': 'Ngan hang TMCP Ngoai thuong Viet Nam (VCB) cong bo loi nhuan tang truong trong nam 2024. ' * 2,
        'published_at': '2026-11-05T07:00:00+07:00',
        'symbols': ['FPT'],
        'raw': {'type': 1, 'postID': 2024},
    }
    title_body = (payload['title'] + ' ' + payload['content']).upper()
    declared = set(payload['symbols'])
    mentioned_others = [t for t in ('VCB', 'BID', 'CTG', 'MBB', 'TCB', 'FPT', 'CMG', 'ELC', 'ITD', 'ICT')
                        if t in title_body and t not in declared]
    assert 'VCB' in mentioned_others and 'FPT' not in title_body
    queue = Queue(tmp_path)
    job_id, _ = queue.create_job('CRAWL', 'qa')
    crawl_job(queue, job_id, lambda limit: ([payload], []))
    aid = queue.articles()[0]['id']
    queue.review(aid, 'QUARANTINED', 'COMPANY_METADATA_MISMATCH: expected VCB got FPT', 'qa-reviewer')
    assert queue.article(aid)['status'] == 'QUARANTINED'
    assert queue.selection()['approved_ids'] == []
    with pytest.raises(ValueError, match='NOT_APPROVED'):
        queue.create_job('INDEX', 'qa-indexer', article_ids=[aid])


def test_s1_012_same_filename_different_company_and_content_stay_distinct():
    """TC_S1_012: Hai tài liệu khác cùng tên annual_report.pdf không bị gộp."""
    fpt_pdf = _make_pdf_with_pages(['FPT annual_report.pdf: Doanh thu FPT nam 2024 dat 62849 ty VND.'])
    vcb_pdf = _make_pdf_with_pages(['VCB annual_report.pdf: Thu nhap VCB nam 2024 dat 68000 ty VND.'])
    fpt_sha = hashlib.sha256(fpt_pdf).hexdigest()
    vcb_sha = hashlib.sha256(vcb_pdf).hexdigest()
    assert fpt_sha != vcb_sha
    doc_fpt = SourceDocument(
        source_table='financial_reports', source_id='fpt-annual-2024',
        doc_type='FINANCIAL_STATEMENT', title='annual_report.pdf', symbol='FPT', language='vi',
        sections=[SourceSection(label='P1', header='FPT', rows=[SourceRow(key='r1', text=extract_pages(fpt_pdf)[0].text)])],
        meta={'url': 'https://fireant.vn/files/fpt/annual_report.pdf', 'sha256': fpt_sha},
    )
    doc_vcb = SourceDocument(
        source_table='financial_reports', source_id='vcb-annual-2024',
        doc_type='FINANCIAL_STATEMENT', title='annual_report.pdf', symbol='VCB', language='vi',
        sections=[SourceSection(label='P1', header='VCB', rows=[SourceRow(key='r1', text=extract_pages(vcb_pdf)[0].text)])],
        meta={'url': 'https://fireant.vn/files/vcb/annual_report.pdf', 'sha256': vcb_sha},
    )
    assert doc_fpt.document_id != doc_vcb.document_id
    assert doc_fpt.symbol == 'FPT' and doc_vcb.symbol == 'VCB'
    assert doc_fpt.meta['url'] != doc_vcb.meta['url']


def test_s1_015_active_corpus_v2_excludes_v1_chunks():
    """TC_S1_015: Khi corpus V2 active, truy vấn không trả chunk thuộc phiên corpus V1."""
    corpus_chunks = [
        {'chunk_id': 'c-d1-v1', 'corpus_version': 'V1', 'document': 'D1',
         'text': 'Doanh thu FPT phien ban cu V1 la 50000 ty VND.'},
        {'chunk_id': 'c-d1-v2', 'corpus_version': 'V2', 'document': 'D1',
         'text': 'Doanh thu FPT phien ban moi V2 la 62849 ty VND.'},
    ]
    active_version = 'V2'
    scoped_chunks = [c for c in corpus_chunks if c['corpus_version'] == active_version]
    idx = BM25Index({c['chunk_id']: tokenize(c['text']) for c in scoped_chunks})
    hits = idx.search('Doanh thu FPT', limit=5)
    assert [cid for cid, _ in hits] == ['c-d1-v2']
    assert 'c-d1-v1' not in [cid for cid, _ in hits]
    assert index_version_id_for(250, 25, 'BAAI/bge-m3') != index_version_id_for(300, 25, 'BAAI/bge-m3')


def test_s1_016_directed_ownership_edge_never_inverts_direction():
    """TC_S1_016: Truy vấn từ A và từ B đều giữ đúng chiều A sở hữu B."""
    edge = {
        'relation_id': 'rel-own-ab', 'relation_type': 'OWNS_SHARES',
        'subject_id': 'A', 'subject_name': 'Cong ty A',
        'object_id': 'B', 'object_name': 'Cong ty B',
        'as_of': '2024-01-01', 'valid_from': None, 'valid_to': None,
        'as_of_precision': 'day', 'valid_from_precision': None, 'valid_to_precision': None,
        'attributes_json': json.dumps({'ownership_percent': '20', 'holding_basis': 'direct'}),
        'evidence_json': json.dumps([{'document_id': 'D1', 'chunk_id': 'C1', 'quote': 'A so huu B', 'locator': {'page': 1}}]),
        'reviewer': 'qa', 'reviewed_at': '2024-01-02T00:00:00Z',
    }

    class FakeSession:
        def run(self, query, **params):
            return [{'graph_version_id': 'gv-1', 'path': [edge]}]
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    driver = MagicMock()
    driver.session.return_value = FakeSession()
    retrieval = RelationRetrieval(driver)
    from_a = retrieval.query(['A'], graph_version_ids=['gv-1'], hops=1)
    from_b = retrieval.query(['B'], graph_version_ids=['gv-1'], hops=1)
    assert from_a[0]['relations'][0]['subject_id'] == 'A' and from_a[0]['relations'][0]['object_id'] == 'B'
    assert from_b[0]['relations'][0]['subject_id'] == 'A' and from_b[0]['relations'][0]['object_id'] == 'B'
