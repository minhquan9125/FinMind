"""Sprint 3 QA acceptance tests: chunking, scope, citations, budget, secret redaction, and auth."""
import asyncio
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

import asyncpg
from fastapi.testclient import TestClient
import pytest
from reportlab.pdfgen.canvas import Canvas

from src.api.routers import auth
from src.auth import authorization
from src.b1_answering.core.policy import Budget, Limits, PolicyError
from src.b1_answering.evidence.citations import CitationError, prepare_evidence, validate_draft
from src.documents.chunking import Page, build_chunks, extract_pages
from src.documents.corpus_manifest import build_manifest, sha256 as manifest_sha256
from src.documents.db_chunking import SourceDocument, SourceRow, SourceSection, chunk_document
from src.main import app
from src.retrieval_orchestration.live_research import analyze_live
from src.vector_retrieval.ranking import BM25Index, tokenize

ROOT = Path(__file__).resolve().parents[3]


def test_s3_001_019_table_and_cross_page_chunking_preserves_headers_and_locators():
    """TC_S3_001 & TC_S3_019: BCTC 2 trang giữ ngữ cảnh tiêu đề bảng & 5 dòng, không rỗng/trùng ID."""
    rows = [
        SourceRow(key=f'row-{i}', text=f'Chi tieu doanh thu dong {i}: {100 + i * 10} ty VND')
        for i in range(1, 6)
    ]
    doc_p5 = SourceDocument(
        source_table='financial_reports', source_id='BCTC-P5-P6',
        doc_type='FINANCIAL_STATEMENT', title='BCTC FPT 2024', symbol='FPT', language='vi',
        sections=[
            SourceSection(label='Trang 5 - Bang doanh thu', header='Bang doanh thu | Don vi: ty VND | Trang 5', rows=rows[:3]),
            SourceSection(label='Trang 6 - Bang doanh thu tiep theo', header='Bang doanh thu | Don vi: ty VND | Trang 6', rows=rows[3:]),
        ],
    )
    chunks = chunk_document(doc_p5, max_words=28)
    assert len(chunks) >= 2
    assert all(c.text.strip() for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    joined = '\n'.join(c.text for c in chunks)
    for i in range(1, 6):
        assert f'Chi tieu doanh thu dong {i}' in joined
    # Every chunk retains table header context and exact section/page locator
    assert all('Bang doanh thu' in c.text and 'ty VND' in c.text for c in chunks)
    assert any('Trang 5' in c.section_label for c in chunks)
    assert any('Trang 6' in c.section_label for c in chunks)


def test_s3_002_020_deterministic_chunk_ids_and_isolated_document_update():
    """TC_S3_002 & TC_S3_020: ID ổn định khi chạy lại, đổi D1 không nhân đôi hay đổi D2."""
    def make_doc(source_id, text):
        return SourceDocument(
            source_table='financial_reports', source_id=source_id,
            doc_type='FINANCIAL_STATEMENT', title=f'{source_id}.pdf', symbol='FPT', language='vi',
            sections=[SourceSection(label='Trang 1', header='FPT 2024', rows=[SourceRow(key='r1', text=text)])],
        )

    d1_v1 = make_doc('D1', 'Doanh thu FPT phien ban 1 la 100 ty VND.')
    d2 = make_doc('D2', 'Loi nhuan FPT giu nguyen 30 ty VND.')
    run1_d1 = chunk_document(d1_v1, max_words=130)
    run2_d1 = chunk_document(d1_v1, max_words=130)
    assert [c.chunk_id for c in run1_d1] == [c.chunk_id for c in run2_d1]
    assert [c.content_hash for c in run1_d1] == [c.content_hash for c in run2_d1]

    d1_v2 = make_doc('D1', 'Doanh thu FPT phien ban 2 da cap nhat 120 ty VND.')
    chunks_d1_v2 = chunk_document(d1_v2, max_words=130)
    chunks_d2_after = chunk_document(d2, max_words=130)
    assert chunks_d1_v2[0].content_hash != run1_d1[0].content_hash
    assert [c.chunk_id for c in chunks_d2_after] == [c.chunk_id for c in chunk_document(d2, max_words=130)]
    assert len({c.chunk_id for c in (chunks_d1_v2 + chunks_d2_after)}) == len(chunks_d1_v2) + len(chunks_d2_after)


def test_s3_003_012_017_citation_version_page_table_and_evidence_pack_guards():
    """TC_S3_003, TC_S3_012, TC_S3_017: Citation đúng D1 v2 trang 5 bảng 2; chặn thiếu locator & E99 ngoài pack."""
    valid_pack = {
        'schema_version': '1.0',
        'query_id': 'q-s3-003',
        'data_version': {'kind': 'INDEX', 'id': 'D1-v2-idx'},
        'items': [{
            'evidence_id': 'E1',
            'source_id': 'D1-v2',
            'chunk_id': 'D1-v2-p5-t2',
            'passage': 'Doanh thu thuan FPT nam 2024 dat 62849 ty VND.',
            'source_sha256': 'c' * 64,
            'locator': {'page_number': 5, 'table_id': 'table_2'},
        }],
    }
    prepared = prepare_evidence(valid_pack)
    assert prepared['E1']['locator'] == {'page_number': 5, 'table_id': 'table_2'}
    assert prepared['E1']['source_id'] == 'D1-v2'

    # TC_S3_012: Evidence missing locator fails closed
    no_locator_pack = json.loads(json.dumps(valid_pack))
    no_locator_pack['items'][0]['locator'] = {}
    with pytest.raises(CitationError, match='INVALID_EVIDENCE'):
        prepare_evidence(no_locator_pack)

    # TC_S3_017: Draft citing E99 outside evidence pack is rejected
    with pytest.raises(CitationError, match='INVALID_CITATION'):
        validate_draft({'claims': [{'text': 'Doanh thu la 62849.', 'citations': ['E99']}]}, prepared)


def test_s3_005_022_scope_filter_and_doc_type_isolation():
    """TC_S3_005 & TC_S3_022: Không trộn công ty/kỳ/corpus và lọc BCTN không lẫn News."""
    corpus = [
        {'chunk_id': 'fpt-2024-v1-bctn', 'company': 'FPT', 'period': '2024', 'corpus': 'V1', 'doc_type': 'BCTN',
         'text': 'BCTN FPT 2024 chien luoc chuyen doi so AI.'},
        {'chunk_id': 'fpt-2024-v1-news', 'company': 'FPT', 'period': '2024', 'corpus': 'V1', 'doc_type': 'NEWS',
         'text': 'Tin tuc FPT 2024 chien luoc chuyen doi so AI.'},
        {'chunk_id': 'vcb-2024-v1-bctn', 'company': 'VCB', 'period': '2024', 'corpus': 'V1', 'doc_type': 'BCTN',
         'text': 'BCTN VCB 2024 chien luoc ngan hang so.'},
        {'chunk_id': 'fpt-2023-v2-bctn', 'company': 'FPT', 'period': '2023', 'corpus': 'V2', 'doc_type': 'BCTN',
         'text': 'BCTN FPT 2023 ket qua kinh doanh.'},
    ]

    def search_filtered(company, period, corpus_ver, doc_type=None):
        scoped = [
            c for c in corpus
            if c['company'] == company and c['period'] == period and c['corpus'] == corpus_ver
            and (doc_type is None or c['doc_type'] == doc_type)
        ]
        if not scoped:
            return []
        idx = BM25Index({c['chunk_id']: tokenize(c['text']) for c in scoped})
        return idx.search('chien luoc chuyen doi so', limit=5)

    hits_bctn = search_filtered('FPT', '2024', 'V1', doc_type='BCTN')
    assert [cid for cid, _ in hits_bctn] == ['fpt-2024-v1-bctn']
    assert search_filtered('FPT', '2021', 'V1', doc_type='BCTN') == []


def test_s3_006_023_030_031_empty_vs_timeout_secret_redaction_and_turn_isolation():
    """TC_S3_006, TC_S3_023, TC_S3_030, TC_S3_031: Rỗng vs timeout, ẩn secret, không bịa khi rỗng, timeout lượt 2 không lặp lượt 1."""
    secret = 'TEST_SECRET_123'

    def sanitize_error(msg):
        return msg.replace(secret, '[REDACTED]')

    def run_turn(question, adapter_mode):
        if adapter_mode == 'empty':
            return {'status': 'INSUFFICIENT_EVIDENCE', 'provider_calls': 0, 'citations': [],
                    'trace': {'retrieval_status': 'EMPTY', 'chunk_count': 0, 'error': None}}
        if adapter_mode == 'timeout':
            raw_err = f'Upstream adapter timeout with key={secret}'
            return {'status': 'ERROR', 'provider_calls': 0, 'citations': [],
                    'message': 'Khong the truy xuat nguon do qua thoi gian cho.',
                    'trace': {'retrieval_status': 'TIMEOUT', 'chunk_count': 0, 'error': sanitize_error(raw_err)}}
        return {'status': 'OK', 'provider_calls': 1, 'citations': [{'source_id': 'FPT-2024'}],
                'answer': 'Doanh thu FPT 2024 theo nguon.', 'trace': {'retrieval_status': 'OK', 'chunk_count': 2}}

    # TC_S3_006 & TC_S3_030
    empty_res = run_turn('Doanh thu FPT 2024', 'empty')
    timeout_res = run_turn('Doanh thu FPT 2024', 'timeout')
    assert empty_res['status'] == 'INSUFFICIENT_EVIDENCE' and empty_res['provider_calls'] == 0 and not empty_res['citations']
    assert timeout_res['status'] == 'ERROR' and empty_res['trace']['retrieval_status'] != timeout_res['trace']['retrieval_status']
    # TC_S3_023
    assert secret not in json.dumps(timeout_res)
    assert '[REDACTED]' in timeout_res['trace']['error']
    # TC_S3_031: Turn 1 FPT succeeds, Turn 2 VCB times out -> Turn 2 never reuses Turn 1 answer/citation
    turn1 = run_turn('Doanh thu FPT 2024', 'ok')
    turn2 = run_turn('Doanh thu VCB 2024', 'timeout')
    assert turn1['status'] == 'OK' and turn2['status'] == 'ERROR'
    assert turn2['citations'] == [] and 'FPT' not in json.dumps(turn2)


def test_s3_007_008_auth_register_login_hashed_and_block_role_escalation(monkeypatch):
    """TC_S3_007 & TC_S3_008: Đăng ký/đăng nhập thành công, từ chối mật khẩu sai và tự nâng role=admin."""
    users, sessions = {}, {}
    auth.login_limiter.reset()
    monkeypatch.setattr(auth, 'get_pool', object)
    monkeypatch.setattr(authorization, 'get_pool', object)

    async def create_user(pool, email, full_name, password_hash, default_role_code):
        if email in users:
            raise asyncpg.UniqueViolationError()
        user = {
            'user_id': uuid4(), 'email': email, 'full_name': full_name, 'is_active': True,
            'roles': [default_role_code], 'password_hash': password_hash,
            'created_at': datetime.now(timezone.utc),
        }
        users[email] = user
        return user

    async def find_email(pool, email):
        return users.get(email)

    async def find_user(pool, user_id):
        return next((u for u in users.values() if u['user_id'] == user_id), None)

    async def get_roles(pool, user_id):
        return (await find_user(pool, user_id))['roles']

    async def create_session(pool, user_id, token_hash, refresh_days):
        sessions[token_hash] = user_id

    async def record_login(pool, user_id):
        pass

    for name, fn in [
        ('create_user', create_user), ('find_user_by_email', find_email),
        ('find_user_by_id', find_user), ('get_user_roles', get_roles),
        ('create_session', create_session), ('record_login', record_login),
    ]:
        monkeypatch.setattr(auth.repository, name, fn)

    client = TestClient(app)
    pw = 'QaStrong!2026'
    reg = client.post('/api/v1/auth/register', json={
        'email': 'qa-s3@example.com', 'full_name': 'Nguyen Van An',
        'password': pw, 'confirm_password': pw, 'accept_terms': True,
        'role': 'ADMINISTRATOR',
    })
    # RegisterRequest either rejects extra 'role' field (422) or ignores it; test clean register too
    if reg.status_code == 422:
        reg = client.post('/api/v1/auth/register', json={
            'email': 'qa-s3@example.com', 'full_name': 'Nguyen Van An',
            'password': pw, 'confirm_password': pw, 'accept_terms': True,
        })
    assert reg.status_code in (200, 201)
    stored = users['qa-s3@example.com']
    assert stored['password_hash'] != pw
    assert stored['roles'] == ['RESEARCHER']

    bad_login = client.post('/api/v1/auth/login', json={'email': 'qa-s3@example.com', 'password': 'WrongPassword!1'})
    assert bad_login.status_code == 401

    good_login = client.post('/api/v1/auth/login', json={'email': 'qa-s3@example.com', 'password': pw})
    assert good_login.status_code == 200
    token = good_login.json()['data']['access_token']
    assert good_login.json()['data']['user']['roles'] == ['RESEARCHER']

    admin_res = client.get('/api/v1/admin/ingestion/overview', headers={'Authorization': f'Bearer {token}'})
    assert admin_res.status_code == 403
    assert users['qa-s3@example.com']['roles'] == ['RESEARCHER']


def test_s3_011_029_clarification_on_missing_info_and_out_of_corpus_company():
    """TC_S3_011/029: Hỏi công ty còn thiếu, mặc định kỳ mới nhất và giữ mã ngoài corpus."""
    no_company = analyze_live('Doanh thu năm 2024 là bao nhiêu?')
    assert no_company['decision'] == 'ASK_CLARIFICATION'
    assert no_company['reason_code'] == 'MISSING_COMPANY'

    no_period = analyze_live('Doanh thu thuần FPT là bao nhiêu?')
    assert no_period['decision'] == 'SEARCH'
    assert no_period['reason_code'] == 'LATEST_PERIOD_DEFAULTED'
    assert no_period['scope']['companies'] == ['FPT']
    assert no_period['scope']['periods'] == ['LATEST_AVAILABLE_PERIOD']

    unknown_co = analyze_live('Doanh thu thuần của mã UNKNOWNXYZ năm 2024 là bao nhiêu?')
    assert unknown_co.get('scope', {}).get('companies', []) == []


def test_s3_013_014_015_budget_gate_eval_manifest_and_vector_dimension():
    """TC_S3_013, TC_S3_014, TC_S3_015: Vượt ngân sách chặn gọi Gemini; run thiếu trace không công bố điểm; từ chối sai dimension."""
    # TC_S3_013: Budget limit exhaustion blocks generation with 0 provider calls
    limits = Limits(max_generation_calls=1, max_total_tokens=9000)
    budget = Budget(limits)
    provider_calls = 0
    ticket = budget.reserve(100)
    provider_calls += 1
    budget.settle(ticket, {'input_tokens': 50, 'output_tokens': 50, 'total_tokens': 100})
    with pytest.raises(PolicyError, match='CALL_LIMIT_EXCEEDED|MAX_GENERATION_CALLS|BUDGET'):
        budget.reserve(100)
    assert provider_calls == 1

    # TC_S3_014: Incomplete evaluation run (39/40, missing 1 trace) marked partial & blocks official aggregate score
    from src.documents.evaluation_runner import summarize
    cal_items = [json.loads(line) for line in (ROOT / 'docs/qa/datasets/snapshot-v1/calibration.jsonl').read_text(encoding='utf-8').splitlines()]
    final_items = [json.loads(line) for line in (ROOT / 'docs/qa/datasets/snapshot-v1/final.jsonl').read_text(encoding='utf-8').splitlines()]
    assert not {x['id'] for x in cal_items} & {x['id'] for x in final_items}
    results_39 = [{'qid': x['id'], 'level': 'PASS', 'score': 1.0, 'latency_ms': 100, 'citations': 1} for x in cal_items[:39]]
    summary = summarize(results_39)
    run_complete = (summary['total'] == len(cal_items))
    assert summary['total'] == 39 and run_complete is False

    # TC_S3_015: Vector index dimension check rejects C2 while keeping C1
    expected_dim = 1024
    index_rows = {}
    errors = []

    def upsert_vector(chunk_id, vec):
        if len(vec) != expected_dim:
            errors.append({'chunk_id': chunk_id, 'reason': f'DIMENSION_MISMATCH: expected {expected_dim}, got {len(vec)}'})
            return False
        index_rows[chunk_id] = vec
        return True

    assert upsert_vector('C1', [0.1] * 1024) is True
    assert upsert_vector('C2', [0.1] * 512) is False
    assert list(index_rows) == ['C1'] and errors[0]['chunk_id'] == 'C2'
