"""Verification behavior, real answering composition, no network or database."""
import asyncio
import copy
import json

import pytest

from src.b1_answering.application.service import complete_retrieval
from src.b1_answering.core.policy import Budget, Limits
from src.b1_answering.providers.gemini import GeminiError
from src.b3_verification.service import CHECKS, CLAIM_CHECKS, enabled, request
from tests.test_live_research import pack


def result():
    return {'status': 'EVIDENCE_READY', 'execution_mode': 'LIVE',
            'scope': {'source_type': 'BCTC', 'metric_code': 'CASH_AND_CASH_EQUIVALENTS',
                      'companies': ['FPT'], 'periods': ['2026-Q2']},
            'evidence_pack': pack()}


class Provider:
    def __init__(self, *, gate=None, verdict=None, error=None):
        self.calls = []
        self.gate = dict.fromkeys(CHECKS, True) if gate is None else gate
        self.verdict = verdict
        self.error = error

    async def count_tokens(self, req):
        return 100

    async def generate(self, req):
        schema = req['generationConfig']['responseJsonSchema']
        body = json.loads(req['contents'][0]['parts'][0]['text'])
        stage = ('verify' if 'draft_faithful' in schema['properties'] else
                 'gate' if 'relevance' in schema['properties'] else 'answer')
        self.calls.append(stage)
        if stage == self.error:
            raise GeminiError('GEMINI_UNAVAILABLE')
        if stage == 'gate':
            payload = copy.deepcopy(self.gate)
        elif stage == 'verify':
            payload = copy.deepcopy(self.verdict) if self.verdict is not None else {
                'draft_faithful': True, 'claims': [
                    {'claim_id': c['claim_id'], 'checks': dict.fromkeys(CLAIM_CHECKS, True)}
                    for c in body['claims']]}
        else:
            item = body['evidence'][0]
            quote = next(s for s in item['passage'].splitlines() if '(CASH_AND_CASH_EQUIVALENTS)' in s)
            payload = {'claims': [{'text': 'FPT ghi nhận tiền và tương đương tiền là 100.',
                'evidence_ids': [item['evidence_id']],
                'support_quotes': [{'evidence_id': item['evidence_id'], 'quote': quote}]}]}
        return {'payload': payload, 'model_version': 'fake-verifier',
                'usage': {'input_tokens': 100, 'output_tokens': 50, 'total_tokens': 150}}


def run(provider, data=None, **kw):
    return asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', data or result(),
        provider=provider, b3_enabled=True, **kw))['answering']


def test_enabled_pipeline_checks_before_generation_and_after_presentation():
    provider = Provider()
    answer = run(provider)
    assert provider.calls == ['gate', 'answer', 'verify']
    assert answer['status'] == 'DRAFT_READY'
    assert answer['verification']['answer_verification']['status'] == 'PASSED'
    assert answer['budget']['calls_used'] == 3
    assert answer['manifest']['mode'] == 'B3_EXPERIMENTAL'


@pytest.mark.parametrize('check', CHECKS)
def test_each_failed_gate_check_prevents_generation(check):
    provider = Provider(gate={**dict.fromkeys(CHECKS, True), check: False})
    answer = run(provider)
    assert provider.calls == ['gate']
    assert answer['reason_code'] == 'B3_EVIDENCE_REJECTED'
    assert answer['draft'] is None


@pytest.mark.parametrize('check', CLAIM_CHECKS)
def test_each_failed_claim_check_suppresses_entire_draft(check):
    verdict = {'draft_faithful': True, 'claims': [{'claim_id': '0',
        'checks': {**dict.fromkeys(CLAIM_CHECKS, True), check: False}}]}
    answer = run(Provider(verdict=verdict))
    assert answer['reason_code'] == 'B3_ANSWER_REJECTED'
    assert answer['draft'] is None and answer['claims'] == [] and answer['citations'] == []


@pytest.mark.parametrize('verdict', [
    {}, {'draft_faithful': True, 'claims': []},
    {'draft_faithful': True, 'claims': [{'claim_id': 'extra', 'checks': dict.fromkeys(CLAIM_CHECKS, True)}]},
    {'draft_faithful': 'true', 'claims': []},
    {'draft_faithful': True, 'claims': [
        {'claim_id': '0', 'checks': dict.fromkeys(CLAIM_CHECKS, True)},
        {'claim_id': '0', 'checks': dict.fromkeys(CLAIM_CHECKS, True)}]},
])
def test_missing_duplicate_unknown_claims_and_wrong_types_fail_closed(verdict):
    answer = run(Provider(verdict=verdict))
    assert answer['reason_code'] == 'B3_INVALID_VERDICT' and answer['draft'] is None


def test_missing_units_cannot_pass_by_string_boolean():
    answer = run(Provider(gate={**dict.fromkeys(CHECKS, True), 'unit': 'true'}))
    assert answer['reason_code'] == 'B3_INVALID_VERDICT'


@pytest.mark.parametrize('stage', ['gate', 'verify'])
def test_provider_failure_does_not_leak_unverified_draft(stage):
    answer = run(Provider(error=stage))
    assert answer['status'] == 'SYSTEM_UNAVAILABLE' and answer['draft'] is None
    assert answer['budget']['unknown_usage'] == 1


def test_generation_source_fallback_is_still_verified():
    provider = Provider(error='answer')
    answer = run(provider)
    assert provider.calls == ['gate', 'answer', 'verify']
    assert answer['verification']['answer_verification']['status'] == 'PASSED'


def test_budget_shared_with_generation_and_verifier():
    provider = Provider()
    limits = Limits(max_generation_calls=2)
    answer = run(provider, limits=limits, budget=Budget(limits))
    assert provider.calls == ['gate', 'answer']
    assert answer['reason_code'] == 'CALL_LIMIT_EXCEEDED' and answer['draft'] is None


def test_corrupt_evidence_never_calls_model():
    data = result(); data['evidence_pack']['items'][0]['passage'] += ' modified'
    provider = Provider()
    answer = run(provider, data)
    assert provider.calls == [] and answer['reason_code'] == 'B3_INVALID_EVIDENCE'


def test_feature_off_keeps_existing_behavior(monkeypatch):
    monkeypatch.delenv('FINMIND_B3_ENABLED', raising=False)
    provider = Provider()
    answer = asyncio.run(complete_retrieval('Tiền FPT?', result(), provider=provider))['answering']
    assert provider.calls == ['answer']
    assert answer['manifest']['mode'] == 'B1' and 'verification' not in answer


def test_environment_opt_in_and_explicit_override(monkeypatch):
    monkeypatch.setenv('FINMIND_B3_ENABLED', '1')
    assert enabled() and not enabled(False)
    with pytest.raises(ValueError): enabled('yes')


def test_private_scope_is_not_sent_to_verifier():
    req = request('evidence_gate', 'test', {'_secret': 'do-not-send', 'companies': ['FPT']}, {})
    assert 'do-not-send' not in json.dumps(req)


def test_timeout_after_reservation_retains_unknown_usage_and_blocks():
    class Slow(Provider):
        async def generate(self, req):
            await asyncio.sleep(10)
    answer = run(Slow(), limits=Limits(read_timeout_seconds=1))
    assert answer['reason_code'] == 'B3_TIMEOUT' and answer['draft'] is None
    assert answer['budget']['unknown_usage'] == 1


def test_cancellation_propagates_and_retains_reservation():
    class Cancelled(Provider):
        async def generate(self, req):
            raise asyncio.CancelledError()
    limits = Limits()
    budget = Budget(limits)
    with pytest.raises(asyncio.CancelledError):
        run(Cancelled(), limits=limits, budget=budget)
    assert budget.snapshot()['unknown_usage'] == 1


def test_verification_does_not_mutate_retrieved_evidence_or_scope():
    data = result(); original = copy.deepcopy(data)
    run(Provider(), data)
    assert data == original


def test_graph_router_cannot_replace_b3_rejection_with_extract(monkeypatch):
    from tests.test_web_chat_router import service
    from src.b3_verification.service import CHECKS
    engine, graph, _ = service()
    engine.provider = Provider(gate={**dict.fromkeys(CHECKS, True), 'entity': False})
    monkeypatch.setenv('FINMIND_B3_ENABLED', '1')
    out = asyncio.run(engine.answer('Ai là Chủ tịch FPT?', 'b3-graph'))
    assert len(graph.calls) == 1
    assert out['answering']['reason_code'] == 'B3_EVIDENCE_REJECTED'
    assert out['answering']['draft'] is None


def test_graph_success_has_no_unverified_postprocessing(monkeypatch):
    from tests.test_web_chat_router import service, Provider as GraphProvider
    class VerifiedGraph(Provider):
        async def generate(self, req):
            properties = req['generationConfig']['responseJsonSchema']['properties']
            if 'claims' in properties and 'draft_faithful' not in properties:
                self.calls.append('answer')
                return await GraphProvider().generate(req)
            return await super().generate(req)
    engine, _, _ = service()
    engine.provider = VerifiedGraph()
    monkeypatch.setenv('FINMIND_B3_ENABLED', '1')
    answer = asyncio.run(engine.answer('Ai là Chủ tịch FPT?', 'b3-success'))['answering']
    assert answer['status'] == 'DRAFT_READY'
    assert answer['verification']['answer_verification']['status'] == 'PASSED'
    assert engine.provider.calls == ['gate', 'answer', 'verify']
    assert 'chưa xác nhận chức vụ hiện tại' not in answer['draft']


def test_rendered_answer_must_not_add_facts():
    verdict = {'draft_faithful': False, 'claims': [{'claim_id': '0',
               'checks': dict.fromkeys(CLAIM_CHECKS, True)}]}
    assert run(Provider(verdict=verdict))['reason_code'] == 'B3_ANSWER_REJECTED'
