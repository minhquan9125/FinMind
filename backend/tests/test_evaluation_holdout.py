"""Contract tests for the admin H80 path. No live corpus or provider is called."""
import json
from datetime import date
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_ingestion, research_chat
from src.auth.authorization import Principal
from src.b1_answering.core.policy import Limits
from src.b1_answering.providers.evaluation_omniroute import EvaluationOmniRoute, ROUTE
from src.b1_answering.providers.gemini import GeminiError
from src.core.usage_tracking import generation_calls
from src.documents import evaluation_profile as profile, evaluation_set
from src.documents import evaluation_snapshot
from src.documents.chunk_reconstruction import ReconstructionError
from src.retrieval_orchestration.web_chat_router import GraphChatError, Neo4jChatRetriever


@pytest.fixture
def private_holdout(tmp_path):
    root = tmp_path / 'evaluation-h80'
    root.mkdir()
    sections = []
    for i in range(1, 81):
        behavior = 'Trả lời.' if i <= 70 else 'Hỏi lại.'
        extra = '- **Nguồn** — Nguồn bổ sung.\n' if i == 11 else ''
        sections.append(f'### H{i:02d} · Nhóm A\n- **Câu hỏi** — Câu {i}?\n- **Kỳ vọng** — {behavior}\n'
                        f'- **Đáp án** — 123.\n- **Nguồn** — Tham chiếu.\n{extra}')
    (root / evaluation_set.HOLDOUT_FILE).write_text('\n'.join(sections), encoding='utf-8')
    return root


def test_private_holdout_and_existing_golden_set_are_separate(private_holdout):
    rows = evaluation_set.load_holdout(private_holdout)
    assert [row['id'] for row in rows] == [f'H{i:02d}' for i in range(1, 81)]
    assert sum(row['expected_behavior'] == 'Trả lời.' for row in rows) == 70
    assert all(row['source'] and not row['verified'] for row in rows)
    assert len(rows[10]['source'].splitlines()) == 2
    assert len(evaluation_set.load_golden()) == 40


def test_duplicate_holdout_field_is_rejected(tmp_path):
    assert evaluation_set.load_holdout(tmp_path) == []
    text = '\n'.join(
        f'### H{i:02d} · Nhóm A\n- **Câu hỏi** — Câu {i}?\n- **Kỳ vọng** — Trả lời.\n'
        '- **Đáp án** — 123.\n- **Nguồn** — Tham chiếu.\n'
        for i in range(1, 81)
    )
    path = tmp_path / evaluation_set.HOLDOUT_FILE
    path.write_text(text.replace('- **Đáp án** — 123.', '- **Đáp án** — 123.\n- **Đáp án** — 456.', 1), encoding='utf-8')
    with pytest.raises(ValueError, match='EVALUATION_HOLDOUT_INVALID'):
        evaluation_set.load_holdout(tmp_path)


@pytest.mark.asyncio
async def test_snapshot_binds_exact_text_and_locator(monkeypatch):
    import hashlib
    text = 'Synthetic source\nTotal assets: 100'
    content_hash = hashlib.sha256(text.encode()).hexdigest()
    row = {'id': 'sample', 'kind': 'BCTC', 'symbol': 'TEST', 'text': text,
           'content_sha256': content_hash, 'source_sha256': 'source-hash',
           'locator': {'period_code': '2025-YEAR', 'source_file': 'private-local-path'}}
    binding, locator = evaluation_snapshot.make_snapshot(row)
    assert 'source_file' not in locator
    assert binding['payload']['source_sha256'] == 'source-hash'

    async def read(conn, uri, expected, cache):
        assert uri == binding['source_uri']
        assert expected['sha256'] == binding['sha256']
        return binding['payload']

    monkeypatch.setattr(evaluation_snapshot, 'read_envelope', read)
    assert await evaluation_snapshot.resolve_snapshot(None, locator, content_hash, {}) == text
    with pytest.raises(ReconstructionError, match='Frozen evaluation evidence differs'):
        await evaluation_snapshot.resolve_snapshot(None, dict(locator, period_code='2024-YEAR'), content_hash, {})


@pytest.mark.asyncio
@pytest.mark.parametrize(('mode', 'channels'), [
    ('B0', {'vector'}), ('B1', {'structured', 'vector'}),
    ('B2', {'structured', 'vector', 'graph'}), ('B3', {'structured', 'vector', 'graph'}),
])
async def test_each_mode_uses_its_native_components(monkeypatch, mode, channels):
    pins = {'corpus_id': 'c', 'index_id': 'i', 'manifest_sha256': 'hash', 'reference_date': date(2026, 12, 26)}

    def pack(kind):
        return {'data_version': {'id': 'i'}, 'corpus_version_id': 'c', 'items': [{'evidence_id': kind}]}

    async def facts(*args, **kwargs):
        assert kwargs['exact_periods']
        return [{'evidence_id': 'structured'}], []

    async def compose(question, result, **options):
        assert options['b3_enabled'] == (mode == 'B3')
        assert set(result['evaluation']['channels']) == channels
        assert {item['evidence_id'] for item in result['evidence_pack']['items']} == channels
        return result

    class Retriever:
        async def _corpus(self):
            return {'index_version_id': 'i', 'manifest_sha256': 'hash'}

        async def retrieve(self, question, scope):
            assert scope['periods'] == ['2025-YEAR']
            return pack('vector')

    class Graph:
        async def check_pin(self, cid, iid):
            assert (cid, iid) == ('c', 'i')

        async def retrieve(self, scope):
            return pack('graph'), []

    monkeypatch.setattr(profile, '_collect_bctc_db_bundle', facts)
    monkeypatch.setattr(profile, 'complete_retrieval', compose)
    g = Graph() if mode in ('B2', 'B3') else None
    engine = profile.HoldoutEvaluation(mode, Retriever(), g, object(), Limits.load(), pins)
    monkeypatch.setattr(engine.resolver, 'resolve', lambda _q: SimpleNamespace(route_hint='BOTH', missing_fields=[], scope={}))
    result = await engine.answer('Tổng tài sản FPT năm 2025 là bao nhiêu?', 'test')
    assert result['status'] == 'EVIDENCE_READY'


def test_graph_version_pin_refuses_other_index_even_with_other_ready_versions():
    versions = [{'graph_version_id': str(i), 'corpus_id': 'c', 'index_version_id': 'i', 'status': 'READY'}
                for i in range(12)]
    reader = SimpleNamespace(versions=lambda **kwargs: versions)
    graph = Neo4jChatRetriever(None, lambda: reader, graph_version_id='9')
    assert graph._pinned_versions(reader, 'c', 'i') == [versions[9]]
    with pytest.raises(GraphChatError, match='GRAPH_PIN_MISMATCH'):
        graph._pinned_versions(reader, 'c', 'wrong')


def test_admin_api_persists_run_mode_and_per_question_log(tmp_path, monkeypatch, private_holdout):
    app = FastAPI()
    app.include_router(admin_ingestion.router)
    mode_log = []

    class Engine:
        async def answer(self, question, session_id):
            mode_log.append((question, session_id))
            return {'query_id': 'native-query', 'status': 'NO_DATA', 'reason_code': 'NO_DATA',
                    'evaluation': {'channels': {'vector': 0}, 'steps': [{'channel': 'vector', 'items': 0}]}}

    async def engine_for(settings, engine, mode, gold):
        assert mode in profile.MODES and len(gold) == 80
        return engine, {'dataset': 'h80', 'mode': mode, 'dataset_sha256': 'fixed'}

    monkeypatch.setattr(admin_ingestion, 'get_settings', lambda: SimpleNamespace(admin_ingestion_directory=tmp_path))
    monkeypatch.setattr(profile, 'configured', lambda _: True)
    monkeypatch.setattr(profile, 'build_holdout_evaluation', engine_for)
    monkeypatch.setattr(research_chat, 'get_store', lambda: SimpleNamespace(engine=Engine()))
    base = '/api/v1/admin/ingestion/evaluation'
    with TestClient(app) as client:
        assert client.get(base + '/questions?dataset=h80').status_code == 401
        app.dependency_overrides[admin_ingestion.access] = lambda: Principal(UUID(int=1), frozenset({'EVALUATOR'}))
        batch = client.get(base + '/questions?dataset=h80').json()
        assert batch['modes'] == ['B0', 'B1', 'B2', 'B3'] and len(batch['items']) == 80
        assert client.post(base + '/runs', json={'dataset': 'h80', 'question_ids': ['H01']}).status_code == 422
        assert client.post(base + '/runs', json={'dataset': 'h80', 'mode': 'B2', 'question_ids': ['Q01']}).status_code == 422
        ids = [item['id'] for item in batch['items']]
        pairs = set()
        for mode in profile.MODES:
            created = client.post(base + '/runs', json={'dataset': 'h80', 'mode': mode, 'question_ids': ids})
            assert created.status_code == 202, created.text
            run = client.get(base + '/runs/' + created.json()['run_id']).json()
            assert run['summary']['evaluation']['mode'] == mode
            assert run['status'] == 'COMPLETED' and run['done'] == 80
            assert [row['qid'] for row in run['results']] == ids
            for row in run['results']:
                assert row['mode'] == mode and row['query_id'] == 'native-query'
                assert row['channels'] == {'vector': 0} and row['provider_usage'] == []
                pairs.add((row['qid'], row['mode']))
    assert len(mode_log) == len(pairs) == 320
    assert [q for q, _ in mode_log] == [item['question'] for item in batch['items']] * 4
    assert len({session for _, session in mode_log}) == 320


@pytest.mark.asyncio
async def test_omniroute_validates_route_and_reports_real_usage():
    response_model = 'gpt-4.1-2025-04-14'

    def reply(req):
        body = json.loads(req.content)
        assert req.url.host == '127.0.0.1' and body['model'] == ROUTE
        return httpx.Response(200, json={'model': response_model, 'choices': [
            {'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}],
            'usage': {'prompt_tokens': 12, 'completion_tokens': 5, 'total_tokens': 17}})

    sent = {'systemInstruction': {'parts': [{'text': 'JSON'}]}, 'contents': [],
            'generationConfig': {'maxOutputTokens': 10, 'responseJsonSchema': {'type': 'object'}}}
    limit = Limits.load()
    provider = EvaluationOmniRoute(limit, '', interval=0, transport=httpx.MockTransport(reply))
    token = generation_calls.set([])
    try:
        result = await provider.generate(sent)
        assert result['payload'] == {'ok': True} and result['usage']['total_tokens'] == 17
        response_model = 'other'
        with pytest.raises(GeminiError, match='EVALUATION_PROVIDER_MODEL_MISMATCH'):
            await provider.generate(sent)
    finally:
        generation_calls.reset(token)
