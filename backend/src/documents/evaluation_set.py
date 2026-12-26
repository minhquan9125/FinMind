"""Golden question set for the admin Evaluation page, read from the team's markdown file.

Two layouts exist in the repo; both are accepted:
  - "- **Câu hỏi**: ..." / "- **Đáp án chuẩn**: ..." with "✅ Đã xác thực" (answers verified against sources)
  - "**Câu hỏi đã sửa:** ..." / "**Đáp án v5 để đối chiếu, chưa duyệt lại:** ..." (answers not approved)
A question is `verified` only when its block carries the check mark.
"""
from __future__ import annotations

import re
from pathlib import Path

GOLDEN_FILE = 'bo cau hoi cua huyen 40 cau.md'
FALLBACK_FILE = 'Golden_TestSet_Lo1_Lo2_TinTuc_GiaCoPhieu.md'
HOLDOUT_FILE = 'FinMind_Holdout80_CauHoi_DapAn_Nguon.md'
_HOLDOUT_HEADING = re.compile(r'^### (H\d{2}) · ([^\n]+)$', re.M)
_HOLDOUT_FIELD = re.compile(r'^- \*\*(Câu hỏi|Kỳ vọng|Đáp án|Nguồn)\*\* — ([^\n]+)$', re.M)
_HOLDOUT_COLUMNS = {'Câu hỏi': 'question', 'Kỳ vọng': 'expected_behavior', 'Đáp án': 'expected', 'Nguồn': 'source'}

_HEAD = re.compile(r'^### (Q\d+)[ \t]*(?:[—-][ \t]*)?(.*)$', re.M)
_QUESTION = re.compile(r'^\s*(?:-\s*)?\*\*Câu hỏi[^*\n]*\*\*:?\s*(.+)$', re.M)
_ANSWER = re.compile(r'^\s*(?:-\s*)?\*\*Đáp án[^*\n]*\*\*:?\s*(.+)$', re.M)
_CATEGORY = re.compile(r'^\*Phân loại:\s*(.+?)\*\s*$', re.M)
_SOURCE_LOCATOR = re.compile(
    r'(?:https?://|Tài liệu gốc|Vị trí đối soát|Chi tiết kiểm chứng|Dữ liệu nền tảng|Nguồn|Locator|\btrang\s+\d+|\.(?:pdf|json)\b|\((?:isa|bsa|cfa)\d*\))',
    re.I,
)


def _clean(text):
    return re.sub(r'\s+', ' ', text.replace('`', '').replace('**', '')).strip()


def parse_golden(text):
    """List of {id, label, category, question, expected, verified}; blocks without both parts are skipped."""
    text = text.replace('\r\n', '\n')
    heads = list(_HEAD.finditer(text))
    items = []
    for index, head in enumerate(heads):
        raw_block = text[head.end(): heads[index + 1].start() if index + 1 < len(heads) else len(text)]
        block = re.split(r'\n##\s+', raw_block, maxsplit=1)[0]
        question, answer = _QUESTION.search(block), _ANSWER.search(block)
        if not question or not answer:
            continue
        category = _CATEGORY.search(block)
        items.append({
            'id': head.group(1), 'label': head.group(2).strip(' ()') or None,
            'category': _clean(category.group(1)) if category else None,
            'question': _clean(question.group(1)), 'expected': _clean(answer.group(1)),
            'verified': ('✅' in block) and bool(_SOURCE_LOCATOR.search(block)),
        })
    return items


def golden_path(root=None):
    base = Path(root) if root else Path(__file__).resolve().parent / 'golden'
    for name in (GOLDEN_FILE, FALLBACK_FILE):
        if (base / name).is_file():
            return base / name
    return None


def load_golden(root=None):
    path = golden_path(root)
    return parse_golden(path.read_text(encoding='utf-8')) if path else []


def load_holdout(root=None):
    """Read the private evaluation set and reject incomplete or ambiguous versions."""
    if root is None:
        from ..core.config import get_settings
        root = get_settings().admin_ingestion_directory / 'evaluation-h80'
    path = Path(root) / HOLDOUT_FILE
    if not path.is_file():
        return []
    text = path.read_text(encoding='utf-8')
    headings = list(_HOLDOUT_HEADING.finditer(text))
    if [match[1] for match in headings] != [f'H{i:02d}' for i in range(1, 81)]:
        raise ValueError('EVALUATION_HOLDOUT_INVALID')
    items = []
    for i, head in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        block = re.split(r'\n## ', text[head.end():end], maxsplit=1)[0]
        fields = _HOLDOUT_FIELD.findall(block)
        sources = [value.strip() for name, value in fields if name == 'Nguồn']
        single = [(name, value.strip()) for name, value in fields if name != 'Nguồn']
        data = {_HOLDOUT_COLUMNS[name]: value for name, value in single}
        if len(single) != 3 or len(data) != 3 or not all(data.values()) or not sources or not all(sources):
            raise ValueError('EVALUATION_HOLDOUT_INVALID')
        items.append({'id': head[1], 'label': head[2], 'category': head[2], 'verified': False,
                      'source': '\n'.join(sources), **data})
    return items
