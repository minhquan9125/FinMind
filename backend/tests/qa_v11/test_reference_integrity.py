"""Independently verify every generated answer against the original JSON bytes."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from src.documents.evaluation_set import parse_golden

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'docs/qa/datasets/snapshot-v1'


def _resolve_pointer(payload, pointer):
    value = payload
    for segment in pointer.strip('/').split('/'):
        if not segment:
            continue
        value = value[int(segment)] if isinstance(value, list) else value[segment]
    return value


def test_generated_reference_set_has_40_80_unique_questions_and_pinned_sources():
    manifest = json.loads((DATA / 'manifest.json').read_text(encoding='utf8'))
    groups = {}
    for split, count in [('calibration', 40), ('final', 80)]:
        raw = (DATA / (split + '.jsonl')).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == manifest['files_sha256'][split]
        items = [json.loads(line) for line in raw.decode('utf8').splitlines()]
        assert len(items) == count
        assert len({item['id'] for item in items}) == count
        for item in items:
            source = ROOT / item['source_path']
            source_bytes = source.read_bytes()
            assert hashlib.sha256(source_bytes).hexdigest() == item['source_sha256']
            payload = json.loads(source_bytes.decode('utf-8-sig'), parse_float=Decimal)
            value = _resolve_pointer(payload, item['locator']['pointer'])
            assert Decimal(str(value)) == Decimal(item['expected_value'])
            assert item['unit'] == 'SOURCE_NATIVE' and item['statement_scope'] == 'UNKNOWN'
        groups[split] = {item['question'] for item in items}
    assert not groups['calibration'].intersection(groups['final'])
    assert manifest['formal_b3_acceptance_approved'] is False


def test_extended_reference_set_has_pinned_sources_and_no_leakage():
    manifest = json.loads((DATA / 'manifest.json').read_text(encoding='utf8'))
    raw = (DATA / 'extended_reference.jsonl').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == manifest['files_sha256']['extended_reference']
    items = [json.loads(line) for line in raw.decode('utf8').splitlines()]
    assert len(items) == manifest['counts']['extended_reference']
    assert len({item['id'] for item in items}) == len(items)
    assert len({item['question'] for item in items}) == len(items)
    for item in items:
        source = ROOT / item['source_path']
        source_bytes = source.read_bytes()
        assert hashlib.sha256(source_bytes).hexdigest() == item['source_sha256']
        payload = json.loads(source_bytes.decode('utf-8-sig'), parse_float=Decimal)
        resolved = _resolve_pointer(payload, item['locator']['pointer'])
        if item['category'] == 'initial_s1_reference':
            assert Decimal(str(resolved)) == Decimal(item['expected_value'])
        elif item['category'] == 'news_event_provenance':
            assert resolved == item['expected_url']
        elif item['category'] == 'router_challenge_refusal':
            assert resolved == item['expected_decision']


def test_question_without_reference_source_cannot_be_verified():
    text = '''### Q01
- **Câu hỏi**: Doanh thu FPT năm 2024 là bao nhiêu?
- **Đáp án chuẩn**: 100 tỷ VND, dữ liệu test.
- **Trạng thái**: ✅ Đã xác thực.
'''
    question = parse_golden(text)
    assert len(question) == 1 and question[0]['id'] == 'Q01'
    assert question[0]['verified'] is False, 'Q01 thiếu mọi URL/locator nguồn phải chưa được xác minh.'
