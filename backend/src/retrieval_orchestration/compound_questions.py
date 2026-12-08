"""Split and merge multi-part user questions without new LLM calls.

Handles two safe deterministic cases:
- R1: one intent (PRICE or NEWS) across 2-3 tickers listed together ("giá FPT và VCB hôm nay").
- R2: 2-3 distinct non-overlapping intents separated by ';', '?', 'và', 'với lại', 'rồi', 'thêm nữa'
  ("giá FPT hôm nay và có bao nhiêu mã có thể xem").
Comparison queries and BCTC multi-metric queries stay unsplit.
"""
from __future__ import annotations

import copy
import re
import uuid

from .retrieval_flow.intent import _fold
from .system_help import classify_system_question

_COMPARE_GUARD_RE = re.compile(r'\b(?:so sanh|chenh lech|hon|vs|versus|doi chieu|cung ky)\b')
_URL_RE = re.compile(r'https?://', re.IGNORECASE)

_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('PRICE', re.compile(r'\b(?:gia|khoi luong|xu huong|rsi|sma)\b')),
    ('NEWS', re.compile(r'\b(?:tin|tin tuc|bai viet|su kien)\b')),
    ('BCTC', re.compile(r'\b(?:doanh thu|loi nhuan|tai san|no phai tra|von chu so huu|bao cao tai chinh|bctc|eps|roe|roa)\b')),
    ('PEOPLE', re.compile(r'\b(?:chu tich|tong giam doc|lanh dao|hoi dong quan tri|hdqt|co dong|cong ty con|cong ty lien ket)\b')),
)

_R2_SEP_RE = re.compile(r'\s*;\s*|\s*\?\s+(?=\S)|\s*(?:,\s*)?\b(?:va|voi lai|roi|them nua)\b\s+')


def _extract_tickers(text: str, sym_set: set[str]) -> list[str]:
    found: list[str] = []
    for match in re.finditer(r'\b[A-Za-z]{3,5}\b', text):
        up = match.group(0).upper()
        if up in sym_set and up not in found:
            found.append(up)
    return found


def _categories(part: str) -> set[str]:
    folded = _fold(part)
    cats = {name for name, pat in _CATEGORY_PATTERNS if pat.search(folded)}
    if classify_system_question(part) is not None:
        cats.add('SYSTEM')
    return cats


def split_compound(text: str, symbols, *, allow_price_r1: bool = True) -> list[str]:
    """Split a safe compound query into sub-questions, otherwise return [text]."""
    if not isinstance(text, str):
        return [text]
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 300 or _URL_RE.search(cleaned):
        return [text]
    folded = _fold(cleaned)
    if len(folded) != len(cleaned):
        return [text]
    if _COMPARE_GUARD_RE.search(folded):
        return [text]

    sym_set = {s.upper() for s in symbols if isinstance(s, str)}
    tickers = _extract_tickers(cleaned, sym_set)
    whole_cats = _categories(cleaned)

    # R1: single intent (PRICE or NEWS) over a ticker list of 2-3 known symbols
    allowed_r1 = {'NEWS'} | ({'PRICE'} if allow_price_r1 else set())
    if 2 <= len(tickers) <= 3 and len(whole_cats) == 1 and whole_cats <= allowed_r1:
        ticker_alt = '|'.join(sorted((re.escape(t) for t in tickers), key=len, reverse=True))
        span_re = re.compile(
            rf'\b({ticker_alt})(?:\s*(?:,|và|va|với|voi|&)\s*\b({ticker_alt})\b)+',
            re.IGNORECASE,
        )
        m = span_re.search(cleaned)
        if m:
            sub_tickers = _extract_tickers(m.group(0), sym_set)
            if len(sub_tickers) == len(tickers):
                return [
                    (cleaned[:m.start()] + sym + cleaned[m.end():]).strip()
                    for sym in sub_tickers
                ]

    # R2: 2-3 distinct non-overlapping intents
    parts: list[str] = []
    pos = 0
    for m in _R2_SEP_RE.finditer(folded):
        chunk = cleaned[pos:m.start()].strip()
        if chunk:
            parts.append(chunk)
        pos = m.end()
    tail = cleaned[pos:].strip()
    if tail:
        parts.append(tail)

    if not 2 <= len(parts) <= 3:
        return [text]

    part_cats: list[str] = []
    for part in parts:
        cats = _categories(part)
        if len(cats) != 1:
            return [text]
        cat = next(iter(cats))
        if cat in part_cats:
            return [text]
        part_cats.append(cat)

    # Preserve additive Graph+Vector ("BOTH") routes that combine subsidiaries/affiliates with BCTC metrics
    # in one natural clause (e.g. "FPT có những công ty con nào và doanh thu thuần...").
    if (
        set(part_cats) == {'PEOPLE', 'BCTC'}
        and ';' not in cleaned
        and '?' not in cleaned[:-1]
        and re.search(r'\b(?:cong ty con|cong ty lien ket)\b', folded)
    ):
        return [text]

    first_tickers = _extract_tickers(parts[0], sym_set)
    if len(first_tickers) == 1:
        inherited = first_tickers[0]
        parts = [
            part if idx == 0 or cat == 'SYSTEM' or _extract_tickers(part, sym_set)
            else f'{part.rstrip(" .?!,")} {inherited}'
            for idx, (part, cat) in enumerate(zip(parts, part_cats))
        ]
    return parts


def merge_compound(parts_results: list[tuple[str, dict]], render, budget_snapshot: dict | None = None) -> dict:
    """Merge sequentially answered sub-results into one COMPOUND response with renumbered citations."""
    rendered_sections: list[str] = []
    citations: list[dict] = []
    compound_parts: list[dict] = []
    evidence_packs: list[dict] = []
    merged_items: list[dict] = []
    seen_evidence_ids: set[str] = set()
    merged_claims: list[dict] = []
    any_gemini = False

    for index, (sub_q, res) in enumerate(parts_results, 1):
        body = (render(res) or '').strip()
        answering = res.get('answering') or {}
        if ((answering.get('manifest') or {}).get('components') or {}).get('gemini'):
            any_gemini = True
        for pack in (res.get('evidence_packs') or ([res['evidence_pack']] if isinstance(res.get('evidence_pack'), dict) else [])):
            if isinstance(pack, dict) and pack.get('items'):
                pack_copy = copy.deepcopy(pack)
                evidence_packs.append(pack_copy)
                for item in pack_copy.get('items') or []:
                    eid = item.get('evidence_id')
                    if eid and eid not in seen_evidence_ids:
                        seen_evidence_ids.add(eid)
                        merged_items.append(item)
        for claim in answering.get('claims') or []:
            if isinstance(claim, dict):
                merged_claims.append(copy.deepcopy(claim))
        part_cites = copy.deepcopy(answering.get('citations') or [])
        offset = len(citations)
        num_cites = len(part_cites)
        if num_cites:
            body = re.sub(
                r'\[(\d+)\]',
                lambda m: f'[{offset + int(m.group(1))}]' if 1 <= int(m.group(1)) <= num_cites else m.group(0),
                body,
            )
            for cite_idx, cite in enumerate(part_cites, 1):
                cite['citation_number'] = offset + cite_idx
                citations.append(cite)
        rendered_sections.append(f'**{index}. {sub_q.strip()}**\n{body}')
        compound_parts.append({
            'question': sub_q,
            'status': res.get('status'),
            'reason_code': res.get('reason_code'),
        })

    draft = '\n\n'.join(rendered_sections)
    last_scope = copy.deepcopy((parts_results[-1][1].get('scope') if parts_results else None) or {})
    return dict(
        request_id=str(uuid.uuid4()),
        query_id=None,
        execution_mode='LIVE',
        b1_decision='COMPOUND',
        status='EVIDENCE_READY',
        reason_code='COMPOUND_ANSWER',
        message=draft,
        scope=last_scope,
        evidence_pack={'schema_version': '1.3', 'items': merged_items, 'evidence_packs': evidence_packs} if merged_items else None,
        errors=[],
        presentation={'sources': 'USED_LINKS' if citations else 'HIDDEN'},
        compound_parts=compound_parts,
        answering={
            'status': 'DRAFT_READY',
            'reason_code': 'COMPOUND_ANSWER',
            'message': 'Trả lời lần lượt từng ý trong câu hỏi.',
            'draft': draft,
            'claims': merged_claims,
            'citations': citations,
            'cautions': [],
            'presentation': None,
            'manifest': {
                'mode': 'B1',
                'response_mode': 'COMPOUND',
                'components': {'gemini': any_gemini},
            },
            'trace': [{'event': 'compound_question', 'parts': len(parts_results)}],
            'budget': budget_snapshot if budget_snapshot is not None else {},
        },
    )
