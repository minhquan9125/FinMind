"""Sprint 6 QA v11 acceptance & integration tests for branch feature/b3-verification-20261203."""
import asyncio
import copy
import json

import pytest

from src.b1_answering.application.service import complete_retrieval
from src.b1_answering.core.policy import Budget, Limits
from src.b3_verification.service import CHECKS, CLAIM_CHECKS, enabled
from src.documents.research_metrics import observed_details
from src.retrieval_orchestration.chat_export import build_export, render_txt
from src.retrieval_orchestration.chat_export_files import render_pdf
from src.retrieval_orchestration.chat_logic import append_turn, new_document, snapshot
from src.retrieval_orchestration.conversation_summary import summarize_session
from tests.test_live_research import pack
from tests.test_web_chat_router import service as graph_router_service


def _b3_result(metric='CASH_AND_CASH_EQUIVALENTS', periods=None, status='EVIDENCE_READY'):
    return {
        'status': status,
        'execution_mode': 'LIVE',
        'scope': {
            'source_type': 'BCTC',
            'metric_code': metric,
            'companies': ['FPT'],
            'periods': periods or ['2026-Q2'],
        },
        'evidence_pack': pack() if status == 'EVIDENCE_READY' else None,
    }


class _ControlledB3Provider:
    def __init__(self, *, gate=None, verdict=None, claim_text=None, quote_override=None, custom_claims=None):
        self.calls = []
        self.gate = dict.fromkeys(CHECKS, True) if gate is None else gate
        self.verdict = verdict
        self.claim_text = claim_text or 'FPT ghi nhận tiền và tương đương tiền là 100.'
        self.quote_override = quote_override
        self.custom_claims = custom_claims

    async def count_tokens(self, req):
        return 100

    async def generate(self, req):
        schema = req['generationConfig']['responseJsonSchema']
        body = json.loads(req['contents'][0]['parts'][0]['text'])
        stage = (
            'verify' if 'draft_faithful' in schema['properties']
            else 'gate' if 'relevance' in schema['properties']
            else 'answer'
        )
        self.calls.append(stage)
        if stage == 'gate':
            payload = copy.deepcopy(self.gate)
        elif stage == 'verify':
            if self.verdict is not None:
                payload = copy.deepcopy(self.verdict)
            else:
                payload = {
                    'draft_faithful': True,
                    'claims': [
                        {'claim_id': c['claim_id'], 'checks': dict.fromkeys(CLAIM_CHECKS, True)}
                        for c in body['claims']
                    ],
                }
        else:
            item = body['evidence'][0]
            quote = self.quote_override or next(
                s for s in item['passage'].splitlines() if '(CASH_AND_CASH_EQUIVALENTS)' in s
            )
            payload = {
                'claims': self.custom_claims or [{
                    'text': self.claim_text,
                    'evidence_ids': [item['evidence_id']],
                    'support_quotes': [{'evidence_id': item['evidence_id'], 'quote': quote}],
                }]
            }
        return {
            'payload': payload,
            'model_version': 'fake-b3-verifier',
            'usage': {'input_tokens': 100, 'output_tokens': 50, 'total_tokens': 150},
        }


def test_s6_116_b3_blocks_when_no_evidence():
    """TC_S6_116: B3 chặn hoàn toàn generation khi không có evidence hợp lệ hoặc NO_DATA (0 call Gemini)."""
    # Empty evidence package -> fail closed before gate/answer model calls
    empty_pack = copy.deepcopy(_b3_result())
    empty_pack['evidence_pack']['items'] = []
    p1 = _ControlledB3Provider()
    out_empty = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', empty_pack, provider=p1, b3_enabled=True))
    ans_empty = out_empty['answering']
    assert p1.calls == []
    assert ans_empty['reason_code'] == 'B3_INVALID_EVIDENCE'
    assert ans_empty['draft'] is None and ans_empty['claims'] == []

    # Upstream retrieval returned NO_DATA -> B3 does not invent claims or invoke gate/verifier
    no_data = _b3_result(status='NO_DATA')
    p2 = _ControlledB3Provider()
    out_nodata = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', no_data, provider=p2, b3_enabled=True))
    ans_nodata = out_nodata['answering']
    assert p2.calls == []
    assert ans_nodata['verification']['evidence_gate']['status'] == 'NOT_RUN'
    assert ans_nodata['draft'] is None


def test_s6_117_b3_blocks_stale_evidence():
    """TC_S6_117: B3 chặn evidence quá hạn (freshness=False) và không gọi generator."""
    provider = _ControlledB3Provider(gate={**dict.fromkeys(CHECKS, True), 'freshness': False})
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert provider.calls == ['gate']
    assert ans['reason_code'] == 'B3_EVIDENCE_REJECTED'
    assert ans['verification']['evidence_gate']['checks']['freshness'] is False
    assert ans['draft'] is None and ans['citations'] == []


def test_s6_118_b3_blocks_conflicting_evidence():
    """TC_S6_118: B3 chặn evidence mâu thuẫn (consistency=False), không phát hành câu trả lời chọn bừa."""
    provider = _ControlledB3Provider(gate={**dict.fromkeys(CHECKS, True), 'consistency': False})
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert provider.calls == ['gate']
    assert ans['reason_code'] == 'B3_EVIDENCE_REJECTED'
    assert ans['verification']['evidence_gate']['checks']['consistency'] is False
    assert ans['draft'] is None


def test_s6_119_b3_enforces_relevance_threshold():
    """TC_S6_119: Evidence không đạt ngưỡng liên quan bị gate chặn; evidence đạt chuẩn qua đủ gate -> answer -> verify."""
    p_low = _ControlledB3Provider(gate={**dict.fromkeys(CHECKS, True), 'relevance': False})
    out_low = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=p_low, b3_enabled=True))
    assert p_low.calls == ['gate']
    assert out_low['answering']['reason_code'] == 'B3_EVIDENCE_REJECTED'

    p_high = _ControlledB3Provider()
    out_high = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=p_high, b3_enabled=True))
    assert p_high.calls == ['gate', 'answer', 'verify']
    assert out_high['answering']['status'] == 'DRAFT_READY'
    assert out_high['answering']['verification']['evidence_gate']['status'] == 'PASSED'


def test_s6_120_b3_blocks_missing_mandatory_branch(monkeypatch):
    """TC_S6_120: Thiếu nhánh bắt buộc trên BOTH/GRAPH bị chặn (branch_coverage=False), router không thay bằng fallback."""
    engine, graph, _ = graph_router_service()
    engine.provider = _ControlledB3Provider(gate={**dict.fromkeys(CHECKS, True), 'branch_coverage': False})
    monkeypatch.setenv('FINMIND_B3_ENABLED', '1')
    out = asyncio.run(engine.answer('Ai là Chủ tịch FPT?', 'qa-b3-branch'))
    assert len(graph.calls) == 1
    assert out['answering']['reason_code'] == 'B3_EVIDENCE_REJECTED'
    assert out['answering']['draft'] is None and out['answering']['claims'] == []


def test_s6_121_b3_blocks_numeric_mismatch_claim():
    """TC_S6_121: Verifier chặn claim chứa số liệu khác fact chuẩn (numerical_accuracy=False)."""
    verdict = {
        'draft_faithful': True,
        'claims': [{'claim_id': '0', 'checks': {**dict.fromkeys(CLAIM_CHECKS, True), 'numerical_accuracy': False}}],
    }
    provider = _ControlledB3Provider(verdict=verdict)
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert provider.calls == ['gate', 'answer', 'verify']
    assert ans['reason_code'] == 'B3_ANSWER_REJECTED'
    assert ans['draft'] is None and ans['claims'] == [] and ans['citations'] == []


@pytest.mark.parametrize('check_name', ['unit', 'period', 'statement_scope'])
def test_s6_122_b3_blocks_unit_period_scope_mismatch(check_name):
    """TC_S6_122: Mismatch về đơn vị (unit), kỳ (period) hoặc phạm vi báo cáo (statement_scope) đều bị verifier chặn."""
    verdict = {
        'draft_faithful': True,
        'claims': [{'claim_id': '0', 'checks': {**dict.fromkeys(CLAIM_CHECKS, True), check_name: False}}],
    }
    provider = _ControlledB3Provider(verdict=verdict)
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert ans['reason_code'] == 'B3_ANSWER_REJECTED'
    assert ans['draft'] is None and ans['claims'] == [] and ans['citations'] == []


def test_s6_123_b3_blocks_wrong_growth_calculation():
    """TC_S6_123: Phép tính tăng trưởng sai so với facts nguồn bị verifier phát hiện và không phát hành."""
    verdict = {
        'draft_faithful': False,
        'claims': [{'claim_id': '0', 'checks': {**dict.fromkeys(CLAIM_CHECKS, True), 'numerical_accuracy': False}}],
    }
    provider = _ControlledB3Provider(
        claim_text='Doanh thu tăng 30% so với năm trước.',
        verdict=verdict,
    )
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert ans['reason_code'] == 'B3_ANSWER_REJECTED'
    assert ans['draft'] is None


def test_s6_124_b3_blocks_uncited_material_claim():
    """TC_S6_124: Claim thiếu citation hợp lệ bị B3 chặn hoàn toàn (citation_coverage=False)."""
    verdict = {
        'draft_faithful': True,
        'claims': [{'claim_id': '0', 'checks': {**dict.fromkeys(CLAIM_CHECKS, True), 'citation_coverage': False}}],
    }
    provider = _ControlledB3Provider(verdict=verdict)
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=provider, b3_enabled=True))
    ans = out['answering']
    assert ans['reason_code'] == 'B3_ANSWER_REJECTED'
    assert ans['draft'] is None and ans['claims'] == []


def test_s6_125_b3_rejects_citation_outside_approved_pack():
    """TC_S6_125: Citation dẫn E99 ngoài evidence pack được duyệt không bao giờ lọt vào câu trả lời phát hành."""
    bad_claims = [{
        'text': 'FPT ghi nhận tiền và tương đương tiền là 100.',
        'evidence_ids': ['E99'],
        'support_quotes': [{'evidence_id': 'E99', 'quote': 'quote ngoai pack'}],
    }]
    # Layer 1 (citation binding + fallback): E99 is stripped and never appears in citations/draft, then B3 verifies fallback
    res = _b3_result()
    approved_ids = {it['evidence_id'] for it in res['evidence_pack']['items']}
    provider = _ControlledB3Provider(custom_claims=bad_claims)
    out = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', res, provider=provider, b3_enabled=True))
    ans = out['answering']
    assert 'E99' not in json.dumps(ans, ensure_ascii=False)
    assert ans['citations'] and all(c['evidence_id'] in approved_ids for c in ans['citations'])

    # Layer 2 (B3 verifier catches unapproved citation / bad claim_id): suppresses draft completely
    bad_verdict = {
        'draft_faithful': True,
        'claims': [{'claim_id': 'E99', 'checks': dict.fromkeys(CLAIM_CHECKS, True)}],
    }
    out_rej = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=_ControlledB3Provider(verdict=bad_verdict), b3_enabled=True))
    assert out_rej['answering']['reason_code'] == 'B3_INVALID_VERDICT'
    assert out_rej['answering']['draft'] is None and out_rej['answering']['citations'] == []


def test_s6_126_b1_disabled_gates_cannot_count_as_b3_and_metrics_separate(monkeypatch):
    """TC_S6_126: Tách bạch manifest B1 (gate=False) và B3_EXPERIMENTAL (gate=True, verifier=True) trong runtime & metrics."""
    monkeypatch.delenv('FINMIND_B3_ENABLED', raising=False)
    p_b1 = _ControlledB3Provider()
    out_b1 = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=p_b1, b3_enabled=False))
    p_b3 = _ControlledB3Provider()
    out_b3 = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=p_b3, b3_enabled=True))

    assert out_b1['answering']['manifest']['mode'] == 'B1'
    assert out_b1['answering']['manifest']['components']['b3_evidence_gate'] is False
    assert out_b1['answering']['manifest']['components']['b3_answer_verification'] is False
    assert observed_details(out_b1)['b3'] == {'b3_evidence_gate': False, 'b3_answer_verification': False}
    assert p_b1.calls == ['answer']

    assert out_b3['answering']['manifest']['mode'] == 'B3_EXPERIMENTAL'
    assert out_b3['answering']['manifest']['components']['b3_evidence_gate'] is True
    assert out_b3['answering']['manifest']['components']['b3_answer_verification'] is True
    assert observed_details(out_b3)['b3'] == {'b3_evidence_gate': True, 'b3_answer_verification': True}
    assert p_b3.calls == ['gate', 'answer', 'verify']


def test_s6_b3_regression_chat_history_citations_export_and_budget(monkeypatch):
    """Kiểm tra tương thích ngược/tác động của B3 lên ngân sách API, lịch sử hội thoại, trích dẫn và xuất TXT/PDF."""
    # 1. Shared Budget accounts all 3 calls (gate + answer + verify) and fails closed if max_generation_calls=2
    p_ok = _ControlledB3Provider()
    out_ok = asyncio.run(complete_retrieval('Tiền FPT quý 2/2026?', _b3_result(), provider=p_ok, b3_enabled=True))
    assert out_ok['answering']['budget']['calls_used'] == 3

    limits_tight = Limits(max_generation_calls=2)
    p_tight = _ControlledB3Provider()
    # Provider limits must match limits per policy
    p_tight.limits = limits_tight
    out_tight = asyncio.run(complete_retrieval(
        'Tiền FPT quý 2/2026?', _b3_result(), provider=p_tight,
        limits=limits_tight, budget=Budget(limits_tight), b3_enabled=True,
    ))
    assert out_tight['answering']['reason_code'] == 'CALL_LIMIT_EXCEEDED'
    assert out_tight['answering']['draft'] is None

    # 2. Rejected turn keeps safe fallback text and exports cleanly without leaking suppressed draft or internal hashes
    out_rej = asyncio.run(complete_retrieval(
        'Tiền FPT quý 2/2026?',
        _b3_result(),
        provider=_ControlledB3Provider(verdict={'draft_faithful': False, 'claims': [{'claim_id': '0', 'checks': dict.fromkeys(CLAIM_CHECKS, True)}]}),
        b3_enabled=True,
    ))

    class _FakeEngine:
        retrieval_timeout = 5
        limits = Limits()

        def __init__(self, responses):
            self._responses = list(responses)

        async def answer(self, text, session_id, live_context, previous_result=None, *, today=None):
            return self._responses.pop(0)

    monkeypatch.setenv('FINMIND_B3_ENABLED', '1')
    assert enabled() is True
    engine = _FakeEngine([out_ok, out_rej])
    doc = new_document('qa-owner', 'sess-b3-1')
    doc = asyncio.run(append_turn(doc, 'Tiền FPT quý 2/2026?', engine))
    doc = asyncio.run(append_turn(doc, 'Câu bị B3 chặn?', engine))

    snap = asyncio.run(snapshot(doc))
    assert snap['revision'] == 2
    assert len(snap['messages']) == 4
    assert snap['messages'][1]['result']['answering']['citations']
    assert snap['messages'][3]['result']['answering']['citations'] == []

    summary = summarize_session(doc)
    assert summary['answering']['status'] == 'DRAFT_READY'

    export_data = build_export(doc)
    txt = render_txt(export_data)
    pdf_bytes = render_pdf(export_data)
    assert export_data['turn_count'] == 2
    assert '100' in txt
    assert 'B3 chưa xác minh' in txt or 'B3_ANSWER_REJECTED' in txt or len(export_data['turns'][1]['sources']) == 0
    assert 'evidence_pack' not in txt and 'source_sha256' not in txt
    assert pdf_bytes.startswith(b'%PDF')
