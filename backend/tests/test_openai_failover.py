import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import admin_ingestion as api
from src.auth.authorization import Principal
from src.b1_answering.core.policy import Budget, Limits, PolicyError
from src.b1_answering.providers.failover import FailoverProvider, generate_budgeted
from src.b1_answering.providers.gemini import GeminiError
from src.b1_answering.providers.key_store import CachedKeys, KeyStore
from src.b1_answering.providers.openai import OpenAIProvider, response_body
from src.b1_answering.providers import openai as openai_module
from src.b1_answering.evidence.prompt import build_request
from src.core.usage_tracking import generation_calls
from src.documents.admin_state import dialect

KEY = 'sk-proj-' + 'X' * 80
SECRET = 'test-only-long-encryption-secret'


class Fake:
    def __init__(self, *, delay=0, error=None, count_delay=0, available=True):
        self.limits = Limits()
        self.delay, self.error, self.count_delay = delay, error, count_delay
        self.calls = 0
        self.enabled = available

    def available(self): return self.enabled

    async def count_tokens(self, request):
        await asyncio.sleep(self.count_delay)
        return 10

    async def generate(self, request):
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.error: raise GeminiError(self.error)
        return {'payload': {'claims': []}, 'usage': {'input_tokens': 10, 'output_tokens': 2, 'total_tokens': 12}}


def run(primary, fallback, *, limits=None, timeout=.01):
    budget, trace = Budget(limits or Limits()), []
    provider = FailoverProvider(primary, fallback, primary_timeout=timeout)
    return asyncio.run(generate_budgeted(provider, {}, budget, trace)), budget.snapshot(), trace


def test_primary_success_never_calls_openai():
    a, b = Fake(), Fake()
    result, budget, trace = run(a, b)
    assert result['provider'] == 'gemini' and a.calls == 1 and b.calls == 0
    assert budget['calls_used'] == 1 and budget['unknown_usage'] == 0


def test_slow_primary_retains_unknown_usage_and_reserves_second_attempt():
    a, b = Fake(delay=1), Fake()
    _, budget, trace = run(a, b)
    assert a.calls == b.calls == 1
    assert budget['calls_used'] == 2 and budget['unknown_usage'] == 1
    assert budget['tokens_reserved'] == 10 + Limits().max_output_tokens + 12
    assert next(e for e in trace if e['event'] == 'provider_failover')['reason_code'] == 'GEMINI_TIMEOUT'


def test_timeout_in_count_does_not_spend_primary_generation_ticket():
    a, b = Fake(count_delay=1), Fake()
    _, budget, _ = run(a, b)
    assert a.calls == 0 and b.calls == 1 and budget['calls_used'] == 1


@pytest.mark.parametrize('code', ['GEMINI_UNAVAILABLE', 'RATE_LIMITED', 'MISSING_API_KEY'])
def test_transport_errors_fail_over_immediately(code):
    a, b = Fake(error=code), Fake()
    _, budget, trace = run(a, b)
    assert b.calls == 1 and budget['calls_used'] == 2
    assert trace[-2]['reason_code'] == code


@pytest.mark.parametrize('code', ['GEMINI_BLOCKED', 'INVALID_GEMINI_JSON', 'INVALID_CITATION', 'OUTPUT_LIMIT_EXCEEDED'])
def test_content_or_validation_failures_do_not_switch_provider(code):
    a, b = Fake(error=code), Fake()
    with pytest.raises(GeminiError, match=code): run(a, b)
    assert b.calls == 0


def test_no_key_does_not_cut_primary_short():
    a, b = Fake(delay=.03), Fake(available=False)
    result, _, trace = run(a, b)
    assert result['provider'] == 'gemini' and b.calls == 0
    assert not any(e['event'] == 'provider_failover' for e in trace)


def test_no_extra_generation_when_call_budget_exhausted():
    a, b = Fake(error='GEMINI_UNAVAILABLE'), Fake()
    with pytest.raises(PolicyError): run(a, b, limits=Limits(max_generation_calls=1))
    assert b.calls == 0


def test_cancellation_propagates_and_never_starts_openai():
    async def check():
        a, b = Fake(delay=1), Fake()
        budget = Budget(Limits())
        task = asyncio.create_task(generate_budgeted(FailoverProvider(a, b), {}, budget, []))
        await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert b.calls == 0 and budget.snapshot()['unknown_usage'] == 1
    asyncio.run(check())


def request():
    return build_request('question', {'e1': {'passage': 'source'}}, Limits())


def test_responses_adapter_preserves_sources_schema_usage_and_has_no_tools():
    seen = []
    def handler(req):
        assert KEY not in str(req.url) and req.headers['authorization'] == 'Bearer ' + KEY
        body = json.loads(req.content); seen.append(body)
        if req.url.path.endswith('/input_tokens'):
            return httpx.Response(200, json={'input_tokens': 20})
        return httpx.Response(200, json={'status': 'completed', 'model': 'gpt-6.1-terra',
                'usage': {'input_tokens': 20, 'output_tokens': 5, 'total_tokens': 25},
                'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"claims": []}'}]}]})
    async def check():
        token = generation_calls.set([])
        try:
            p = OpenAIProvider(Limits(), key_source=lambda: ([KEY], []), transport=httpx.MockTransport(handler))
            assert await p.count_tokens(request()) == 20
            result = await p.generate(request())
            assert result['usage']['total_tokens'] == 25 and result['payload'] == {'claims': []}
            assert generation_calls.get()[0]['model'] == 'gpt-6.1-terra'
            assert generation_calls.get()[0]['usage']['total_tokens'] == 25
        finally: generation_calls.reset(token)
    asyncio.run(check())
    assert 'source' in seen[0]['input'][1]['content']
    assert seen[1]['store'] is False and 'tools' not in seen[1]
    assert seen[1]['text']['format']['schema'] == request()['generationConfig']['responseJsonSchema']


@pytest.mark.parametrize('status,expected', [(401, 'OPENAI_KEY_REJECTED'), (429, 'OPENAI_RATE_LIMITED'), (500, 'OPENAI_UNAVAILABLE')])
def test_transport_errors_are_safe_codes(status, expected):
    p = OpenAIProvider(Limits(), key_source=lambda: ([KEY], []),
                       transport=httpx.MockTransport(lambda r: httpx.Response(status, text=KEY)))
    with pytest.raises(GeminiError, match=expected) as exc: asyncio.run(p.generate(request()))
    assert KEY not in str(exc.value)


@pytest.mark.parametrize('output,expected', [
    ([{'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'declined'}]}], 'OPENAI_BLOCKED'),
    ([{'type': 'message', 'content': [42]}], 'INVALID_OPENAI_RESPONSE'),
    ([{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"claims":[],"claims":[]}'}]}], 'INVALID_OPENAI_RESPONSE'),
])
def test_refusals_and_malformed_output_do_not_become_answers(output, expected):
    p = OpenAIProvider(Limits(), key_source=lambda: ([KEY], []),
           transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'status': 'completed', 'output': output})))
    with pytest.raises(GeminiError, match=expected): asyncio.run(p.generate(request()))


def test_key_store_encryption_isolation_and_hot_toggle(tmp_path):
    google = KeyStore(tmp_path, SECRET)
    store = KeyStore(tmp_path, SECRET, provider='openai')
    source = CachedKeys([], store, ttl=0)
    assert source()[0] == []
    item = store.add('fallback', KEY, 'admin')
    assert google.list() == [] and source()[0] == [KEY]
    assert KEY not in (tmp_path / 'research-metrics.sqlite').read_text(errors='replace')
    assert KEY not in json.dumps(store.list())
    store.set_enabled(item['id'], False)
    assert source()[0] == []
    store.delete(item['id'])
    assert source()[0] == []


def test_pg_openai_boolean_translation():
    sql, args = dialect('UPDATE openai_keys SET enabled=? WHERE id=?', [0, 'x'])
    assert args[0] is False
    sql, args = dialect('SELECT * FROM openai_keys WHERE enabled=1', [])
    assert 'enabled=true' in sql


def test_fallback_answer_still_passes_existing_citation_validation():
    import copy
    from src.b1_answering.application.service import complete_retrieval
    from src.b1_answering.hoi import DEMO_PACK
    class Invented(Fake):
        async def generate(self, request):
            out = await super().generate(request)
            out.update(provider='openai', model_version='gpt-6.1-terra')
            out['payload'] = {'claims': [{'text': 'invented fact', 'evidence_ids': ['nonexistent']}]}
            return out
    limits = Limits()
    out = asyncio.run(complete_retrieval('question', {'status': 'EVIDENCE_READY',
            'execution_mode': 'FIXTURE', 'evidence_pack': copy.deepcopy(DEMO_PACK)},
            provider=FailoverProvider(Fake(error='GEMINI_UNAVAILABLE'), Invented()), limits=limits))
    assert out['answering']['reason_code'] == 'INVALID_CITATION'
    assert out['answering']['draft'] is None
    assert out['answering']['manifest']['provider_used'] == 'openai'
    assert out['answering']['manifest']['billing_policy'] == 'PROVIDER_API_ACCOUNT'


def test_openai_admin_endpoints_are_write_only_and_require_admin(tmp_path, monkeypatch):
    settings = SimpleNamespace(admin_ingestion_directory=tmp_path,
              gemini_keys_secret=SimpleNamespace(get_secret_value=lambda: SECRET),
              openai_model='gpt-6.1-terra', gemini_failover_timeout_seconds=30)
    monkeypatch.setattr(api, 'get_settings', lambda: settings)
    async def probe(*args): return 'OK'
    monkeypatch.setattr(openai_module, 'probe_key', probe)
    app = FastAPI(); app.include_router(api.router)
    base = '/api/v1/admin/ingestion/openai-keys'
    with TestClient(app) as c:
        assert c.get(base).status_code == 401
        app.dependency_overrides[api.access] = lambda: Principal(UUID(int=1), frozenset({'ADMINISTRATOR'}))
        response = c.post(base, json={'key': KEY, 'label': 'backup'})
        assert response.status_code == 201
        ident = response.json()['item']['id']
        listing = c.get(base)
        assert listing.json()['primary_timeout_seconds'] == 30
        assert KEY not in listing.text + response.text
        bad = c.post(base, json={'key': KEY + ' invalid', 'label': 'bad'})
        assert bad.status_code == 422 and KEY not in bad.text
        assert c.post(base + '/' + ident + '/test').json()['result'] == 'OK'
        assert c.patch(base + '/' + ident, json={'enabled': False}).status_code == 200
        assert c.delete(base + '/' + ident).status_code == 200
        app.dependency_overrides.clear()
        for method, path in [('post', ''), ('patch', '/' + ident), ('delete', '/' + ident), ('post', '/' + ident + '/test')]:
            assert getattr(c, method)(base + path).status_code == 401
