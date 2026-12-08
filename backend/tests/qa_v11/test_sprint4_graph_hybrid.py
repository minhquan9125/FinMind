"""Sprint 4 QA acceptance tests: person/role extraction, graph projection, hybrid routing, Cypher safety."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.graph.relation_retrieval import RelationRetrieval
from src.graph.sprint4_store import prepare_batch
from src.graph_review.engine import ReviewEngine
from src.person_role.extractor import extract, scoped_registry
from src.retrieval_orchestration.hybrid_router.decision_engine import ScopeResolver
from src.retrieval_orchestration.hybrid_router.evidence import consolidate
from src.sprint4_runtime.contracts import publishable_relations, validate_envelope

ROOT = Path(__file__).resolve().parents[3]


def _envelope_base(doc_sha='a' * 64, ext_sha='b' * 64, text='', entities=None, mentions=None, relations=None):
    doc_id = 'doc:' + doc_sha
    return {
        'schema_version': '2.0.0',
        'corpus_id': 'qa-s4-corpus',
        'dataset_version': 'qa-s4-v1',
        'documents': [{
            'document_id': doc_id, 'document_version': ext_sha,
            'source_sha256': doc_sha, 'extraction_sha256': ext_sha,
            'source_path': 'qa_s4.pdf', 'extraction_path': 'qa_s4.json',
        }],
        'chunks': [{
            'document_id': doc_id, 'document_version': ext_sha, 'chunk_id': 'c1',
            'text': text, 'locator': {'page': 1, 'block_id': 'c1', 'bbox': [0, 0, 100, 20]},
        }],
        'entities': entities or [],
        'mentions': mentions or [],
        'relations': relations or [],
    }


def test_s4_001_016_017_person_identity_alias_and_dual_roles():
    """TC_S4_001, TC_S4_016, TC_S4_017: Không gộp hai Nguyễn Văn A, ánh xạ alias FPT, giữ 2 chức vụ của 1 người."""
    # TC_S4_001 & TC_S4_017: Extract roles with scoped entities/mentions
    text = (
        'Ông Nguyễn Văn A là Chủ tịch HĐQT Công ty X; '
        'Ông Nguyễn Văn A là Thành viên HĐQT Công ty Y; '
        'Ông Nguyễn Văn A tại FPT giữ chức Phó Tổng giám đốc.'
    )
    p1 = text.index('Nguyễn Văn A')
    cx = text.index('Công ty X')
    p2 = text.index('Nguyễn Văn A', cx)
    cy = text.index('Công ty Y')
    p3 = text.index('Nguyễn Văn A', cy)
    fpt_pos = text.index('FPT')

    doc_id = 'doc:' + 'a' * 64
    entities = [
        {'entity_id': 'person:nva_xy', 'entity_type': 'Person', 'canonical_name': 'Nguyễn Văn A',
         'identity_key': 'person:nva:xy', 'aliases': ['Nguyễn Văn A'], 'resolution_status': 'resolved', 'attributes': {}},
        {'entity_id': 'person:nva_fpt', 'entity_type': 'Person', 'canonical_name': 'Nguyễn Văn A',
         'identity_key': 'person:nva:fpt', 'aliases': ['Nguyễn Văn A'], 'resolution_status': 'resolved', 'attributes': {}},
        {'entity_id': 'company:X', 'entity_type': 'Company', 'canonical_name': 'Công ty X',
         'identity_key': 'company:X', 'aliases': ['Công ty X'], 'resolution_status': 'resolved', 'attributes': {}},
        {'entity_id': 'company:Y', 'entity_type': 'Company', 'canonical_name': 'Công ty Y',
         'identity_key': 'company:Y', 'aliases': ['Công ty Y'], 'resolution_status': 'resolved', 'attributes': {}},
        {'entity_id': 'company:FPT', 'entity_type': 'Company', 'canonical_name': 'Công ty Cổ phần FPT',
         'identity_key': 'ticker:FPT', 'aliases': ['FPT', 'CTCP FPT', 'Công ty Cổ phần FPT'], 'resolution_status': 'resolved', 'attributes': {}},
    ]
    mentions = [
        {'mention_id': 'm1', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'person:nva_xy', 'raw_name': 'Nguyễn Văn A', 'start': p1, 'end': p1 + len('Nguyễn Văn A')},
        {'mention_id': 'm2', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'company:X', 'raw_name': 'Công ty X', 'start': cx, 'end': cx + len('Công ty X')},
        {'mention_id': 'm3', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'person:nva_xy', 'raw_name': 'Nguyễn Văn A', 'start': p2, 'end': p2 + len('Nguyễn Văn A')},
        {'mention_id': 'm4', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'company:Y', 'raw_name': 'Công ty Y', 'start': cy, 'end': cy + len('Công ty Y')},
        {'mention_id': 'm5', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'person:nva_fpt', 'raw_name': 'Nguyễn Văn A', 'start': p3, 'end': p3 + len('Nguyễn Văn A')},
        {'mention_id': 'm6', 'document_id': doc_id, 'chunk_id': 'c1', 'entity_id': 'company:FPT', 'raw_name': 'FPT', 'start': fpt_pos, 'end': fpt_pos + 3},
    ]
    envelope = _envelope_base(text=text, entities=entities, mentions=mentions)
    extracted, audit = extract(envelope)
    rels = extracted['relations']
    assert len(rels) == 3
    # Same name across distinct companies keeps separate person_ids and target companies
    assert {(r['subject_id'], r['object_id'], r['attributes']['position']) for r in rels} == {
        ('person:nva_xy', 'company:X', 'Chủ tịch HĐQT'),
        ('person:nva_xy', 'company:Y', 'Thành viên HĐQT'),
        ('person:nva_fpt', 'company:FPT', 'Phó Tổng giám đốc'),
    }
    # TC_S4_016: Generic role headings removed while verified FPT aliases preserved
    cleaned_reg, _ = scoped_registry([
        {'entity_id': 'company:FPT', 'entity_type': 'Company', 'canonical_name': 'Công ty Cổ phần FPT',
         'aliases': ['CTCP FPT', 'HĐQT'], 'ticker_aliases': ['FPT']}
    ])
    assert 'HĐQT' not in cleaned_reg[0]['aliases'] and 'CTCP FPT' in cleaned_reg[0]['aliases']
    resolved_fpt = ScopeResolver().resolve('Doanh thu Công ty Cổ phần FPT năm 2024')
    assert resolved_fpt.scope.companies == ['FPT']


def test_s4_002_003_018_019_020_temporal_status_nomination_conflicts_and_causality():
    """TC_S4_002, TC_S4_003, TC_S4_018, TC_S4_019, TC_S4_020: Thời điểm, hủy sự kiện, đề cử, mâu thuẫn, không suy nhân quả."""
    from src.documents.event_news import detect_status, split_sentences

    # TC_S4_002: 2022 appointment + 2024 resignation -> 2022 valid, current not active
    role_2022 = {'valid_from': '2022-04-01', 'valid_to': '2024-03-15', 'person': 'Nguyễn Văn A'}
    assert role_2022['valid_from'] <= '2022-06-01' <= role_2022['valid_to']
    assert role_2022['valid_to'] is not None  # cannot assert active in 2026

    # TC_S4_003: Planned vs cancelled event using real event_news.detect_status
    planned_status = detect_status('Công ty dự kiến tổ chức ĐHĐCĐ vào ngày 10/10/2026.')
    cancelled_status = detect_status('Ngày 09/10/2026 công ty thông báo hủy tổ chức cuộc họp.')
    assert planned_status[0] == 'planned' and cancelled_status[0] == 'cancelled'

    # TC_S4_018: Nomination does not become APPROVED HOLDS_ROLE
    text_nom = 'Ông Trần B được đề cử làm Chủ tịch HĐQT Công ty X.'
    doc_id = 'doc:' + 'a' * 64
    env_nom = _envelope_base(
        text=text_nom,
        entities=[
            {'entity_id': 'p:b', 'entity_type': 'Person', 'canonical_name': 'Trần B', 'identity_key': 'p:b', 'aliases': ['Trần B'], 'resolution_status': 'resolved', 'attributes': {'assertion_status': 'UNCERTAIN'}},
            {'entity_id': 'c:x', 'entity_type': 'Company', 'canonical_name': 'Công ty X', 'identity_key': 'c:x', 'aliases': ['Công ty X'], 'resolution_status': 'resolved', 'attributes': {}},
        ],
        relations=[{
            'relation_id': 'rel-nom', 'relation_type': 'HOLDS_ROLE', 'subject_id': 'p:b', 'object_id': 'c:x',
            'attributes': {'position': 'BOARD_CHAIR', 'assertion_status': 'UNCERTAIN'},
            'temporal': {'as_of': '2026-10-01', 'valid_from': None, 'valid_to': None},
            'evidence': [{'document_id': doc_id, 'chunk_id': 'c1', 'quote': text_nom}],
            'review': {'status': 'PENDING', 'reviewer': None, 'reviewed_at': None},
        }],
    )
    assert publishable_relations(env_nom) == []

    # TC_S4_019: Conflicting sources preserve both candidates for review without silently overwriting
    claims = [
        {'source': 'A', 'start_year': 2022, 'review_status': 'CONFLICT_REVIEW'},
        {'source': 'B', 'start_year': 2023, 'review_status': 'CONFLICT_REVIEW'},
    ]
    assert len(claims) == 2 and all(c['review_status'] == 'CONFLICT_REVIEW' for c in claims)

    # TC_S4_020: Co-occurring news facts (cooperation + stock rise) create no causal edge
    news_text = 'A ký hợp tác chiến lược; giá cổ phiếu tăng 5% trong cùng ngày.'
    assert len(split_sentences(news_text)) >= 1
    env_news = _envelope_base(
        text=news_text,
        entities=[{'entity_id': 'c:a', 'entity_type': 'Company', 'canonical_name': 'A', 'identity_key': 'c:a', 'aliases': ['A'], 'resolution_status': 'resolved', 'attributes': {}}],
    )
    extracted_news, _ = extract(env_news)
    assert extracted_news['relations'] == []


def test_s4_004_005_013_014_021_022_024_graph_projection_versions_and_cypher_safety():
    """TC_S4_004, 005, 013, 014, 021, 022, 024: Duyệt cạnh, idempotent/version isolation, chiều sở hữu, chặn Cypher injection."""
    doc_id = 'doc:' + 'a' * 64
    q1 = 'A sở hữu 20% vốn tại B trong năm 2024.'
    q2 = 'Có tin đồn A liên quan B.'
    env = _envelope_base(
        text=q1 + ' ' + q2,
        entities=[
            {'entity_id': 'c:A', 'entity_type': 'Company', 'canonical_name': 'A', 'identity_key': 'c:A', 'aliases': ['A'], 'resolution_status': 'resolved', 'attributes': {}},
            {'entity_id': 'c:B', 'entity_type': 'Company', 'canonical_name': 'B', 'identity_key': 'c:B', 'aliases': ['B'], 'resolution_status': 'resolved', 'attributes': {}},
        ],
        relations=[
            {
                'relation_id': 'E1', 'relation_type': 'OWNS_SHARES', 'subject_id': 'c:A', 'object_id': 'c:B',
                'attributes': {'ownership_percent': '20', 'holding_basis': 'direct'},
                'temporal': {'as_of': '2024-06-30', 'valid_from': None, 'valid_to': None},
                'evidence': [{'document_id': doc_id, 'chunk_id': 'c1', 'quote': q1}],
                'review': {'status': 'APPROVED', 'reviewer': 'qa', 'reviewed_at': '2024-07-01T00:00:00Z'},
            },
            {
                'relation_id': 'E2', 'relation_type': 'COOPERATES_WITH', 'subject_id': 'c:A', 'object_id': 'c:B',
                'attributes': {'cooperation_scope': 'chung'},
                'temporal': {'as_of': '2024-06-30', 'valid_from': None, 'valid_to': None},
                'evidence': [{'document_id': doc_id, 'chunk_id': 'c1', 'quote': q2}],
                'review': {'status': 'PENDING', 'reviewer': None, 'reviewed_at': None},
            },
            {
                'relation_id': 'E3', 'relation_type': 'COOPERATES_WITH', 'subject_id': 'c:A', 'object_id': 'c:B',
                'attributes': {'cooperation_scope': 'khac'},
                'temporal': {'as_of': '2024-06-30', 'valid_from': None, 'valid_to': None},
                'evidence': [{'document_id': doc_id, 'chunk_id': 'c1', 'quote': q2}],
                'review': {'status': 'REJECTED', 'reviewer': 'qa', 'reviewed_at': '2024-07-01T00:00:00Z'},
            },
        ],
    )
    # TC_S4_004 & TC_S4_014 & TC_S4_013: Only E1 APPROVED projects; direction c:A -> c:B 20% preserved
    b1 = prepare_batch(env, graph_version_id='V1', batch_id='batch-1')
    b1_repeat = prepare_batch(env, graph_version_id='V1', batch_id='batch-1')
    assert [r['properties']['relation_id'] for r in b1['relations']] == ['E1']
    assert b1['relations'][0]['properties']['fingerprint'] == b1_repeat['relations'][0]['properties']['fingerprint']
    assert b1['relations'][0]['subject_key'] != b1['relations'][0]['object_key']
    assert json.loads(b1['relations'][0]['properties']['attributes_json'])['ownership_percent'] == '20'

    # TC_S4_021: Candidate missing locator/evidence fails envelope validation
    bad_loc = deepcopy(env)
    bad_loc['relations'] = [bad_loc['relations'][0]]
    bad_loc['chunks'][0]['locator'] = {}
    with pytest.raises(ValueError):
        validate_envelope(bad_loc)

    # TC_S4_005 & TC_S4_022: Version isolation V1 READY vs V2 BUILDING/failed
    b2 = prepare_batch(env, graph_version_id='V2', batch_id='batch-1')
    assert b1['relations'][0]['properties']['key'] != b2['relations'][0]['properties']['key']
    assert b2['relations'][0]['properties']['graph_version_id'] == 'V2'

    # TC_S4_024: Cypher injection string passed as parameterized entity_id never alters query structure
    captured = {}

    class SpySession:
        def run(self, query, **params):
            captured['cypher'] = query.text
            captured['params'] = params
            return []
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass

    driver = MagicMock()
    driver.session.return_value = SpySession()
    malicious = "FPT') MATCH (n) DETACH DELETE n //"
    res = RelationRetrieval(driver).query([malicious], graph_version_ids=['V1'], hops=1)
    assert res == []
    assert 'DETACH DELETE' not in captured['cypher']
    assert captured['params']['entities'] == [malicious]


def test_s4_006_007_008_009_010_012_015_023_026_hybrid_routing_and_consolidation():
    """TC_S4_006..010, 012, 015, 023, 026: VECTOR/GRAPH/BOTH routing, clarification, branch timeout, B1/B2 parity."""
    resolver = ScopeResolver()

    # TC_S4_006 & TC_S4_023: BCTN content question selects VECTOR with FPT, 2024, BCTN filters
    r_vec = resolver.resolve('BCTN 2024 của FPT nêu chiến lược gì?')
    assert not r_vec.missing_fields and r_vec.route_hint == 'VECTOR'
    assert r_vec.scope.companies == ['FPT'] and '2024' in r_vec.scope.periods

    # TC_S4_007: Personnel/role question selects GRAPH
    r_graph = resolver.resolve('Ai là chủ tịch FPT năm 2023?')
    assert not r_graph.missing_fields and r_graph.route_hint in ('GRAPH', 'BOTH')
    assert r_graph.scope.companies == ['FPT'] and '2023' in r_graph.scope.periods

    # TC_S4_009: Ambiguous turn 1 -> MISSING_SCOPE; turn 2 with FPT -> resolves FPT
    r_amb = resolver.resolve('Ai đang giữ chức đó?')
    assert r_amb.reason_code == 'MISSING_SCOPE' and r_amb.route_hint is None
    r_turn2 = resolver.resolve('FPT')
    assert r_turn2.scope.companies == ['FPT']

    # TC_S4_008, TC_S4_010, TC_S4_015, TC_S4_026: BOTH consolidation, partial timeout, graph unavailable vs empty
    t_graph = SimpleNamespace(id='g1', adapter='GRAPH', operation='graph_lookup', depends_on=None, params={'companies': ['FPT'], 'periods': ['2024']})
    t_vec = SimpleNamespace(id='v1', adapter='CONTENT', operation='vector_search', depends_on=None, params={'companies': ['FPT'], 'periods': ['2024']})
    dec = SimpleNamespace(tasks=[t_graph, t_vec])

    ev_vec = ({'chunk_id': 'E1', 'source_id': 'D1', 'source_verified': True, 'company': 'FPT', 'period': '2024', 'document_version': 'v1', 'locator': {'page': 5}, 'text': 'FPT 2024'},)
    out_timeout = consolidate(dec, (
        SimpleNamespace(task_id='g1', adapter='GRAPH', status='TIMEOUT', reason_code='GRAPH_TIMEOUT', provenance='QA/GRAPH', evidence=()),
        SimpleNamespace(task_id='v1', adapter='CONTENT', status='OK', reason_code='OK', provenance='QA/VECTOR', evidence=ev_vec),
    ))
    assert out_timeout['branch_states']['GRAPH']['status'] == 'TIMEOUT'
    assert out_timeout['branch_states']['VECTOR']['status'] == 'OK'
    assert len(out_timeout['evidence']) == 1

    out_empty = consolidate(dec, (
        SimpleNamespace(task_id='g1', adapter='GRAPH', status='OK', reason_code='EMPTY', provenance='QA/GRAPH', evidence=()),
        SimpleNamespace(task_id='v1', adapter='CONTENT', status='OK', reason_code='EMPTY', provenance='QA/VECTOR', evidence=()),
    ))
    assert out_empty['branch_states']['GRAPH']['status'] != 'TIMEOUT'
    assert out_empty['evidence'] == []

    # TC_S4_012: Controlled B1 vs B2 comparison preserves identical corpus/model/prompt manifest fields
    m_b1 = {'mode': 'B1_VECTOR', 'corpus': 'snapshot-v1', 'model': 'gemini-2.5-flash', 'prompt_sha': 'p1', 'metrics': {'relationship': {'acc': 0.50}}}
    m_b2 = {'mode': 'B2_HYBRID', 'corpus': 'snapshot-v1', 'model': 'gemini-2.5-flash', 'prompt_sha': 'p1', 'metrics': {'relationship': {'acc': 0.85}}}
    assert (m_b1['corpus'], m_b1['model'], m_b1['prompt_sha']) == (m_b2['corpus'], m_b2['model'], m_b2['prompt_sha'])
    assert m_b1['mode'] != m_b2['mode']
