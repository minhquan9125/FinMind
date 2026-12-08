"""Workbook acceptance checks for HTTP authorization, upload and operations.

External providers and persistent production stores are replaced at their IO
boundaries. Route validation, role checks, parsing and application services run.
"""
import asyncio
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from reportlab.pdfgen.canvas import Canvas

from src.api.routers import documents, search, admin_ingestion, research_chat
from src.auth.authorization import Principal, current_principal
from src.core.config import get_settings
from src.documents import repository
from src.documents.embeddings import get_embedding_service
from src.documents.api_budget import ApiBudget
from src.documents.research_metrics import ResearchMetrics


def pdf_bytes(text='QA document D content'):
    stream = BytesIO()
    page = Canvas(stream)
    page.drawString(50, 740, text)
    page.save()
    return stream.getvalue()


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(documents.router)
    app.include_router(search.router)
    settings = get_settings().model_copy(update={'admin_ingestion_directory': tmp_path})
    roles = {'values': frozenset({'RESEARCHER'})}
    app.dependency_overrides[current_principal] = lambda: Principal(UUID(int=31), roles['values'])
    app.dependency_overrides[get_settings] = lambda: settings
    class Embedder:
        def embed_texts(self, texts):
            return [[1.0, 0.0] for _ in texts]
        def embed_query(self, text):
            return [1.0, 0.0]
    app.dependency_overrides[get_embedding_service] = Embedder
    monkeypatch.setattr(documents, 'get_pool', object)
    monkeypatch.setattr(search, 'get_pool', object)
    saved = {}
    async def ensure(*args):
        return 'qa-index'
    async def create(pool, filename, page_count, file_type, size, digest, doc_type):
        identity = str(uuid4())
        saved[identity] = {'id': identity, 'filename': filename, 'file_type': file_type,
                           'sha256': digest, 'rows': []}
        return identity
    async def store(*args):
        return str(uuid4())
    async def insert(pool, ident, index, rows):
        saved[ident]['rows'] = rows
    async def get_document(pool, ident):
        return saved.get(ident)
    async def get_chunks(pool, ident, index):
        return saved[ident]['rows']
    async def vector_search(pool, ident, index, vector, top_k):
        return [{**row, 'score': .93} for row in saved[ident]['rows'][:top_k]]
    for name, function in [('ensure_index_version', ensure), ('create_document', create),
                           ('insert_chunks', insert), ('get_document', get_document),
                           ('get_chunks', get_chunks), ('vector_search', vector_search)]:
        monkeypatch.setattr(repository, name, function)
    monkeypatch.setattr('src.documents.upload_source.store_upload_source', store)
    yield TestClient(app), roles, saved


def test_researcher_upload_403_engineer_same_pdf_creates_document(upload_client):
    client, roles, saved = upload_client
    file = ('qa.pdf', pdf_bytes(), 'application/pdf')
    denied = client.post('/api/documents', files={'file': file})
    assert denied.status_code == 403 and saved == {}
    roles['values'] = frozenset({'DATA_ENGINEER'})
    response = client.post('/api/documents', files={'file': file})
    assert response.status_code == 200
    document = response.json()
    assert document['id'] in saved and document['page_count'] == 1
    assert document['chunk_count'] == 1
    assert saved[document['id']]['rows'][0]['text'] == 'QA document D content'
    assert saved[document['id']]['rows'][0]['page'] == 1


def test_upload_and_read_by_document_id_never_mix_other_document(upload_client):
    client, roles, saved = upload_client
    roles['values'] = frozenset({'DATA_ENGINEER'})
    ids = []
    for name, content in [('D', 'QA document D reference marker'), ('E', 'QA document E exclusive marker')]:
        response = client.post('/api/documents', files={'file': (name+'.pdf', pdf_bytes(content), 'application/pdf')})
        assert response.status_code == 200
        ids.append(response.json()['id'])
    assert ids[0] != ids[1]
    chunks = client.get('/api/documents/'+ids[0]+'/chunks')
    assert chunks.status_code == 200
    assert chunks.json()[0]['page'] == 1
    assert 'D reference marker' in chunks.json()[0]['text']
    roles['values'] = frozenset({'RESEARCHER'})
    result = client.post('/api/search', json={'document_id': ids[0], 'query': 'reference', 'top_k': 3})
    assert result.status_code == 200
    assert result.json()['results']
    for row in result.json()['results']:
        assert 'D reference marker' in row['text'] and 'E exclusive marker' not in row['text']
        assert row['page'] == 1 and row['chunk_index'] == 0


def test_register_rejects_out_of_scope_brokerage_and_portfolio(accounts=None):
    from src.auth.schemas import RegisterRequest
    from pydantic import ValidationError
    fields = dict(full_name='QA Person', email='qa-private@example.com', password='QA-Password!2026',
                  confirm_password='QA-Password!2026', accept_terms=True)
    for forbidden in ('brokerage_password', 'brokerage_account', 'portfolio'):
        with pytest.raises(ValidationError) as error:
            RegisterRequest.model_validate({**fields, forbidden: 'QA-BROKER-SECRET-CANARY'})
        assert any(item['type'] == 'extra_forbidden' and item['loc'] == (forbidden,)
                   for item in error.value.errors())


def test_weekly_token_cost_aggregation_from_two_known_requests(tmp_path):
    metrics = ResearchMetrics(tmp_path)
    date = datetime(2026, 11, 5, 1, tzinfo=timezone.utc)
    for input_count, output_count in [(100,20),(200,30)]:
        metrics.record(str(uuid4()),date.isoformat(),50,{},[{'model':'qa-model','usage':{
            'input_tokens':input_count, 'output_tokens':output_count, 'total_tokens':input_count+output_count}}])
    # The previous Sunday in Vietnam must stay outside the current Monday-Sunday window.
    previous_sunday = datetime(2026, 11, 1, 23, 59, tzinfo=timezone(timedelta(hours=7)))
    metrics.record(str(uuid4()), previous_sunday.astimezone(timezone.utc).isoformat(), 50, {}, [{
        'model': 'qa-model', 'usage': {'input_tokens': 100000, 'output_tokens': 100000, 'total_tokens': 200000},
    }])
    budget = ApiBudget(tmp_path)
    budget.save({'mode':'paid','period':'week','limit_usd':'10','warn_at':80,
                 'rates':[{'model':'qa-model','input_per_million':'1','output_per_million':'2'}]},
                'qa','exact weekly oracle',None)
    # Both requests are in the same week, but are made the day before the query.
    snapshot = budget.snapshot(date + timedelta(days=1))
    assert snapshot['usage']['period'] == 'week'
    assert snapshot['usage']['starts_at'] == '2026-11-02T00:00:00+07:00'
    assert snapshot['usage']['ends_at'] == '2026-11-09T00:00:00+07:00'
    assert Decimal(snapshot['usage']['used_usd']) == Decimal('0.0004')
    assert snapshot['usage']['complete'] is True


def test_warmup_timeout_sets_error_state_instead_of_ready(monkeypatch):
    from types import SimpleNamespace
    import src.main as main
    async def slow():
        await asyncio.sleep(1)
    async def embedder():
        return SimpleNamespace(is_ready=True)
    from src.api.routers import research_chat
    monkeypatch.setattr(main, 'settings', SimpleNamespace(research_chat_live=True, research_warmup_enabled=True,
        research_warmup_timeout_seconds=.01))
    async def slow_thread(*args, **kwargs):
        await slow()
    monkeypatch.setattr('asyncio.to_thread', slow_thread)
    fake_app = SimpleNamespace(state=SimpleNamespace())
    asyncio.run(main.warmup_research(fake_app))
    state = fake_app.state.research_warmup
    assert state['status'] != 'ready'
    assert 'WARMUP_TIMEOUT' in json.dumps(state)
