"""Exact numerical inputs from the Review v11 router cases."""
import pytest

from src.retrieval_orchestration.intent_routing import decide_intent_route
from src.retrieval_orchestration.intent_fallback_contract import validate_fallback_response


def rank(first, second):
    return {'ranking_policy': 'cosine-max-per-label-v1',
            'score_type': 'COSINE_SIMILARITY_NOT_PROBABILITY',
            'groups': [{'intent_label': 'PERSON_ROLE', 'score': first},
                       {'intent_label': 'NEWS', 'score': second}]}


def decide(first, second):
    return decide_intent_route(rank(first, second), question='Ai là Chủ tịch FPT năm 2024?',
                               company_ticker='FPT', period='2024', allow_direct_search=True)


def test_cosine_confidence_064_and_066_with_gap_009():
    below = decide(.64, .55)
    assert below['decision'] == 'NEED_FALLBACK'
    assert below['reason_code'] == 'LOW_CONFIDENCE'
    above = decide(.66, .57)
    assert above['reason_code'] not in {'LOW_CONFIDENCE', 'LOW_CONFIDENCE_AND_SMALL_GAP', 'SMALL_GAP'}
    assert above['scope']['company_ticker'] == 'FPT'


def test_gap_007_and_009_at_top_score_080():
    close = decide(.80, .73)
    assert close['decision'] == 'NEED_FALLBACK'
    assert close['reason_code'] == 'SMALL_GAP'
    separated = decide(.80, .71)
    assert separated['reason_code'] not in {'SMALL_GAP', 'LOW_CONFIDENCE_AND_SMALL_GAP'}


def request():
    return {'question': 'Ai là Chủ tịch FPT năm 2024?',
            'conversation_scope': {'company_ticker': 'FPT', 'period': '2024'},
            'allowed_labels': ['SO_LIEU', 'BCTC_BCTN', 'NEWS', 'CHUC_VU', 'QUAN_HE',
                               'XU_HUONG', 'KET_HOP', 'CLARIFY']}


def response():
    return {'intent_label': 'CHUC_VU', 'route': 'GRAPH', 'confidence': .85,
            'extracted_company': 'FPT', 'extracted_period': '2024', 'reason': 'Tra cứu chức vụ'}


@pytest.mark.parametrize('confidence,valid', [(.59, False), (.61, True)])
def test_provider_confidence_059_and_061(confidence, valid):
    result = validate_fallback_response({**response(), 'confidence': confidence}, request=request())
    assert (result['status'] == 'FALLBACK_VALIDATED') is valid
    if not valid:
        assert result['reason_code'] == 'LOW_PROVIDER_CONFIDENCE'
        assert result['route'] == 'ASK_CLARIFICATION'


def test_fallback_missing_label_rejected():
    result = validate_fallback_response({'confidence': .9}, request=request())
    assert result['status'] == 'FALLBACK_FAILED'
    assert result['route'] == 'ASK_CLARIFICATION'
    assert result['clarification_question']


def test_unknown_label_and_timeout_never_select_route():
    malformed = validate_fallback_response({**response(), 'intent_label': 'UNKNOWN'}, request=request())
    timeout = validate_fallback_response(response(), request=request(), timed_out=True)
    for result in (malformed, timeout):
        assert result['status'] == 'FALLBACK_FAILED'
        assert result['route'] == 'ASK_CLARIFICATION'
        assert result['clarification_question']
    assert timeout['reason_code'] == 'PROVIDER_TIMEOUT'
