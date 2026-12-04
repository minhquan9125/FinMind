"""Build public export data for a chat session: a sourced summary and the saved turns.

The summary reuses summarize_session (saved, sourced answers only; nothing is generated again).
Internal ids, hashes and evidence packs never leave the server.
"""
from datetime import datetime, timedelta, timezone
import re

from .conversation_summary import period_text, summarize_session

VIETNAM = timezone(timedelta(hours=7))
DISCLAIMER = ('Chỉ hỗ trợ nghiên cứu · Không phải khuyến nghị đầu tư. Thông tin chỉ để tham khảo, nghiên cứu. '
              'Chúng tôi không chịu trách nhiệm về quyết định đầu tư của bạn.')
RESET = ('/new', '/moi')
_UNIT_RE = re.compile(
    r'(?:tỷ đồng|tỷ VND|triệu đồng|triệu VND|nghìn đồng|nghìn VND|VND|VNĐ|USD|%)',
    re.IGNORECASE,
)
_MISSING_RESULT_STATUSES = frozenset({'INSUFFICIENT_EVIDENCE', 'NO_DATA', 'NO_EVIDENCE'})
_MISSING_ANSWER_STATUSES = frozenset({'INSUFFICIENT_EVIDENCE', 'BUDGET_EXCEEDED', 'SYSTEM_UNAVAILABLE'})
_MISSING_REASON_CODES = frozenset({
    'NO_EVIDENCE', 'INVALID_EVIDENCE', 'NOT_STATED_IN_SOURCE',
    'REQUESTED_PERIOD_NOT_IN_SOURCE', 'MISSING_PERIOD_DATA', 'NO_COMPANY_DATA',
    'DAILY_BUDGET_EXCEEDED',
})


def _local(stamp):
    try:
        return datetime.fromisoformat(stamp).astimezone(VIETNAM).strftime('%d/%m/%Y %H:%M')
    except (TypeError, ValueError):
        return None


def _clean_period(value):
    if isinstance(value, (list, tuple)):
        cleaned = [str(v).strip() for v in value if isinstance(v, (str, int)) and str(v).strip()]
        return period_text(cleaned) if cleaned else None
    if isinstance(value, (str, int)):
        text = str(value).strip()
        if not text:
            return None
        return 'kỳ gần nhất' if text == 'LATEST_AVAILABLE_PERIOD' else text
    return None


def _safe_locator(cite, locator):
    """Extract only public, human-readable citation locator metadata (never internal IDs/hashes)."""
    parts = []
    source_type = cite.get('source_type') or locator.get('source_type') or locator.get('doc_type')
    if isinstance(source_type, str) and source_type.strip():
        parts.append(source_type.strip())
    page = locator.get('page_number') if locator.get('page_number') is not None else locator.get('page')
    if isinstance(page, int) and not isinstance(page, bool) and page > 0:
        parts.append(f'Trang {page}')
    section = locator.get('section') or locator.get('statement')
    if isinstance(section, str) and section.strip() and section.strip() != 'Nội dung':
        parts.append(section.strip())
    table = locator.get('table') or locator.get('table_id')
    if isinstance(table, str) and table.strip():
        parts.append(f'Bảng {table.strip()}')
    published = locator.get('published_at') or locator.get('as_of') or cite.get('published_at')
    if isinstance(published, str) and published.strip():
        parts.append(f'Ngày {published.strip()[:10]}')
    return ' · '.join(parts) or None


def _extract_source_period(cite, locator):
    for raw in (
        cite.get('period'),
        locator.get('period'),
        locator.get('period_code'),
        locator.get('reporting_period'),
        locator.get('reporting_year'),
        locator.get('fiscal_year'),
    ):
        val = _clean_period(raw)
        if val:
            return val
    return None


def _extract_unit(cite=None, scope=None, answering=None, answer_text=''):
    for candidate in (
        (cite or {}).get('unit'),
        ((cite or {}).get('locator') or {}).get('unit'),
        (scope or {}).get('unit'),
        ((answering or {}).get('presentation') or {}).get('unit'),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    if isinstance(answer_text, str) and answer_text:
        m = _UNIT_RE.search(answer_text)
        if m:
            return m.group(0)
    return None


def _missing_data_notice(result, answering, sources):
    r_status = result.get('status')
    a_status = answering.get('status')
    reason = answering.get('reason_code') or result.get('reason_code')
    if (
        r_status in _MISSING_RESULT_STATUSES
        or a_status in _MISSING_ANSWER_STATUSES
        or reason in _MISSING_REASON_CODES
    ):
        msg = (answering.get('message') or result.get('message') or '').strip()
        if msg:
            return f'Thiếu dữ liệu nguồn: {msg}'
        return 'Thiếu dữ liệu hoặc bằng chứng đầy đủ trong kho nguồn cho yêu cầu này.'
    if not sources and r_status == 'ASK_CLARIFICATION':
        return 'Thiếu phạm vi dữ liệu (cần làm rõ mã, kỳ báo cáo hoặc chỉ tiêu).'
    return None


def _sources(citations):
    sources = []
    for index, cite in enumerate(citations or [], 1):
        locator = cite.get('locator') or {}
        entry = {
            'number': cite.get('citation_number', index),
            'title': cite.get('title') or 'Nguồn',
            'url': locator.get('url') or locator.get('source_url') or cite.get('url'),
        }
        period = _extract_source_period(cite, locator)
        unit = _extract_unit(cite=cite)
        loc_label = _safe_locator(cite, locator)
        if period:
            entry['period'] = period
        if unit:
            entry['unit'] = unit
        if loc_label:
            entry['locator'] = loc_label
        sources.append(entry)
    return sources


def build_export(doc, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(VIETNAM)
    turns, companies, periods, units, missing_notices, question = [], [], [], [], [], None
    for message in doc.get('messages') or []:
        if message.get('role') == 'user':
            question = None if message.get('content', '').strip().lower() in RESET else message
        elif message.get('role') == 'assistant' and question is not None:
            result = message.get('result') or {}
            scope = result.get('scope') or {}
            answering = result.get('answering') or {}
            for company in scope.get('companies') or []:
                if company not in companies:
                    companies.append(company)
            sources = _sources(answering.get('citations'))
            turn_period = _clean_period(scope.get('periods')) or next(
                (s['period'] for s in sources if s.get('period')), None
            )
            turn_unit = (
                next((s['unit'] for s in sources if s.get('unit')), None)
                or _extract_unit(scope=scope, answering=answering, answer_text=message.get('content', ''))
            )
            missing_notice = _missing_data_notice(result, answering, sources)
            if turn_period and turn_period not in periods:
                periods.append(turn_period)
            if turn_unit and turn_unit not in units:
                units.append(turn_unit)
            if missing_notice:
                missing_notices.append(f'Lượt {len(turns) + 1}: {missing_notice}')
            turn_entry = {
                'asked_at': _local(question.get('timestamp')),
                'question': question.get('content', ''),
                'answer': message.get('content', ''),
                'sources': sources,
                'period': turn_period,
                'unit': turn_unit,
                'missing_data_notice': missing_notice,
            }
            turns.append(turn_entry)
            question = None
    try:
        summary = summarize_session(doc)
        answer = summary.get('answering') or {}
        summary_text, summary_sources = answer.get('draft') or summary.get('message'), _sources(answer.get('citations'))
    except Exception:  # a summary failure must not block downloading the conversation itself
        summary_text, summary_sources = 'Chưa tạo được phần tóm tắt cho phiên này.', []
    return {
        'title': 'FinMind – Tóm tắt hội thoại',
        'exported_at': now.strftime('%d/%m/%Y %H:%M'),
        'companies': companies,
        'periods': periods,
        'units': units,
        'missing_data_notices': missing_notices,
        'turn_count': len(turns),
        'summary': {'text': summary_text, 'sources': summary_sources},
        'turns': turns,
        'disclaimer': DISCLAIMER,
    }


def _source_lines(sources, indent=''):
    lines = []
    for s in sources:
        meta = []
        if s.get('period'):
            meta.append(f'Kỳ: {s["period"]}')
        if s.get('unit'):
            meta.append(f'Đơn vị: {s["unit"]}')
        if s.get('locator'):
            meta.append(s['locator'])
        meta_part = f' ({"; ".join(meta)})' if meta else ''
        url_part = f' — {s["url"]}' if s['url'] else ''
        lines.append(f'{indent}[{s["number"]}] {s["title"]}{meta_part}{url_part}')
    return lines


def render_txt(data):
    rule = '=' * 72
    head = f'Xuất lúc: {data["exported_at"]} · {data["turn_count"]} lượt hỏi đáp'
    if data['companies']:
        head += ' · Doanh nghiệp: ' + ', '.join(data['companies'])
    if data.get('periods'):
        head += ' · Kỳ báo cáo: ' + ', '.join(data['periods'])
    if data.get('units'):
        head += ' · Đơn vị: ' + ', '.join(data['units'])
    lines = [data['title'].upper(), head, rule, 'I. TÓM TẮT', '', data['summary']['text'] or '']
    if data.get('missing_data_notices'):
        lines += ['', 'Lưu ý thiếu dữ liệu:', *(' - ' + n for n in data['missing_data_notices'])]
    if data['summary']['sources']:
        lines += ['', 'Nguồn của phần tóm tắt:', *_source_lines(data['summary']['sources'])]
    lines += ['', rule, 'II. CHI TIẾT HỎI ĐÁP', '']
    for number, turn in enumerate(data['turns'], 1):
        when = f'[{turn["asked_at"]}] ' if turn['asked_at'] else ''
        lines += [f'{number}. {when}Hỏi: {turn["question"]}']
        meta_parts = []
        if turn.get('period'):
            meta_parts.append(f'Kỳ: {turn["period"]}')
        if turn.get('unit'):
            meta_parts.append(f'Đơn vị: {turn["unit"]}')
        if meta_parts:
            lines.append('   Phạm vi: ' + ' · '.join(meta_parts))
        lines += ['   Trả lời:', *('   ' + line for line in (turn['answer'] or '').splitlines())]
        if turn.get('missing_data_notice'):
            lines.append('   Lưu ý thiếu dữ liệu: ' + turn['missing_data_notice'])
        if turn['sources']:
            lines += ['   Nguồn:', *_source_lines(turn['sources'], '   ')]
        lines.append('')
    lines += [rule, data['disclaimer']]
    return '\n'.join(lines) + '\n'
