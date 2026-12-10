"""Conversational small-talk, courtesy prefix, and refusal suggestion helpers.

All matching is deterministic on folded text. Never calls an LLM or modifies
financial evidence/scope.
"""
from __future__ import annotations

import copy
import hashlib
import re
import uuid

from .input_normalization import registered_symbols
from .retrieval_flow.intent import TICKERS, _fold

_FILLER = (
    r'(?:rat nhieu|nhe ban|a|ah|oi|nhe|nha|nhi|ha|ban|bn|b|ad|admin|bot|'
    r'finmind|em|anh|chi|nhieu|qua|lam|vay|the|day|di|ne|nek)'
)

_KIND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        'GREETING',
        re.compile(
            rf'^(?:xin chao|chao buoi (?:sang|trua|chieu|toi)|chao|hello|helo|hi|hey|alo|a lo|good morning|good evening)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'THANKS',
        re.compile(
            rf'^(?:cam on|cam ong|camon|thanks you|thank you|thanks|thank|tks|thx|ty)'
            rf'(?:\s+(?:vi da giup|nhieu|nhe))?(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'GOODBYE',
        re.compile(
            rf'^(?:tam biet|bye bye|bye|bai bai|bai|hen gap lai|good night|chuc ngu ngon|see you|toi di day|di day|off nhe|thoi nhe)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'ACK',
        re.compile(
            rf'^(?:da vang|duoc roi|dc roi|hieu roi|ro roi|biet roi|okela|okie|okay|oke|ok|oki|uhm|uh|um|uk|u|vang|da|duoc|tot|good|nice)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'PRAISE',
        re.compile(
            rf'^(?:ban gioi qua|hay qua|gioi qua|ban gioi|tuyet voi|tuyet|xuat sac|qua hay|good job|well done)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'COMPLAINT',
        re.compile(
            rf'^(?:ban khong hieu|khong hieu gi|tra loi sai|tra loi do|khong dung|ko dung|sai roi|sai|do qua|te qua|chan qua|vo dung|kem qua|ngu qua)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'IDENTITY',
        re.compile(
            rf'^(?:ban ten gi|ten ban la gi|ai tao ra ban|ban la nguoi hay may|ban la bot a|ban co phai ai khong|ban la chatgpt a|ban la nguoi that a)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
    (
        'HOW_ARE_YOU',
        re.compile(
            rf'^(?:ban khoe khong|khoe khong|ban on khong|dao nay ban the nao|ban the nao|'
            rf'how are you(?:\s+(?:doing|today|to\s+day|right\s+now))?)'
            rf'(?:\s+{_FILLER})*$'
        ),
    ),
)

_LAUGH_RE = re.compile(
    r'^(?:(?:ha){2,}|(?:hi){2,}|(?:he){2,}|(?:ha\s+)+ha|(?:hi\s+)+hi|(?:he\s+)+he|kaka+|lol|=\)\)+|:\)\)+)$'
)
_TRAILING_EMOTICON_RE = re.compile(r'(?:\s*(?:[:;][dD\)\(]+|=+\)+))+\s*$')
_TIME_OF_DAY_RE = re.compile(r'\bchao buoi (sang|trua|chieu|toi)\b')

_COURTESY_GREETING_THANKS_RE = re.compile(
    r'^\s*(?:xin\s+chao|chao(?:\s+buoi\s+(?:sang|trua|chieu|toi))?|hello|helo|hi|hey|alo|a\s+lo|'
    r'cam\s+on|cam\s+ong|camon|thanks\s+you|thank\s+you|thanks|thank|tks|thx)'
    r'(?:\s+(?:ban|bn|b|ad|admin|bot|finmind|oi|nha|nhe|nhi|nhieu|em|anh|chi|a))*\s*'
    r'[,!.;:\-\r\n]+\s*(.+)$',
    re.S,
)
_COURTESY_ACK_RE = re.compile(
    r'^\s*(?:okay|oke|ok)(?:\s+(?:ban|bn|b|nhe|nha|nhi|oi|a))?(?:\s*[,!.;:\-\r\n]+\s*|\s+)(.+)$',
    re.S,
)

_TEMPLATES: dict[str, tuple[str, ...]] = {
    'GREETING': (
        'Chào bạn! Mình là FinMind, trợ lý nghiên cứu cổ phiếu có trích dẫn nguồn. Bạn muốn xem giá, báo cáo tài chính, lãnh đạo hay tin tức của mã nào?',
        'Xin chào! Hôm nay bạn muốn tìm hiểu doanh nghiệp nào? Bạn có thể hỏi giá, doanh thu, lợi nhuận, ban lãnh đạo hoặc tin tức mới.',
        'Chào bạn, rất vui được hỗ trợ! Gõ mã cổ phiếu (ví dụ FPT, VCB) kèm điều bạn muốn biết là mình tra ngay.',
    ),
    'THANKS': (
        'Không có gì, rất vui được giúp bạn! Bạn cần tra thêm mã nào nữa không?',
        'Cảm ơn bạn! Nếu cần, mình có thể xem tiếp tin tức hoặc giá của mã vừa hỏi.',
        'Rất vui vì giúp được bạn. Cứ hỏi tiếp khi cần nhé!',
    ),
    'GOODBYE': (
        'Tạm biệt bạn! Hẹn gặp lại lần sau.',
        'Chào bạn nhé, chúc bạn một ngày tốt lành!',
        'Hẹn gặp lại! Lịch sử trò chuyện vẫn được lưu để bạn xem lại.',
    ),
    'ACK': (
        'Dạ, bạn cần mình tra thêm gì không?',
        'Ok bạn! Muốn xem tiếp nội dung nào cứ nhắn nhé.',
        'Đã rõ. Bạn có thể hỏi tiếp về giá, báo cáo tài chính hoặc tin tức.',
    ),
    'PRAISE': (
        'Cảm ơn bạn đã khen! Mình luôn kèm nguồn để bạn kiểm chứng lại.',
        'Cảm ơn bạn! Còn mã hay chỉ tiêu nào bạn muốn xem tiếp không?',
    ),
    'COMPLAINT': (
        'Xin lỗi nếu câu trả lời chưa đúng ý bạn. Bạn có thể bấm “Xem nguồn” để kiểm tra, hoặc nói rõ mã, chỉ tiêu và kỳ báo cáo để mình tra lại.',
        'Mình xin lỗi! Bạn thử hỏi cụ thể hơn, ví dụ “Lợi nhuận sau thuế FPT năm 2024”, để mình trả lời chính xác hơn nhé.',
    ),
    'IDENTITY': (
        'Mình là FinMind – trợ lý nghiên cứu tài chính, trả lời dựa trên dữ liệu và nhận định có điều kiện từ nguồn kiểm chứng (báo cáo tài chính, giá, tin tức, đồ thị doanh nghiệp); không đưa khuyến nghị mua/bán cá nhân hóa hay giá mục tiêu.',
        'Mình là trợ lý nghiên cứu cổ phiếu FinMind. Mọi số liệu đều lấy từ kho báo cáo, bảng giá và tin tức đã kiểm chứng; không tư vấn mua/bán cá nhân hóa hay cam kết lợi nhuận.',
    ),
    'HOW_ARE_YOU': (
        'Mình vẫn ổn và sẵn sàng hỗ trợ! Hôm nay bạn muốn xem mã nào?',
        'Cảm ơn bạn đã hỏi thăm! Mình luôn sẵn sàng tra cứu giá, báo cáo tài chính và tin tức doanh nghiệp giúp bạn.',
    ),
    'LAUGH': (
        'Bạn cần mình tra cứu gì tiếp không?',
        'Vui ghê! Muốn xem thêm mã nào cứ nhắn mình nhé.',
    ),
}

_TOD_LABELS = {'sang': 'sáng', 'trua': 'trưa', 'chieu': 'chiều', 'toi': 'tối'}


def _folded_raw(text: str) -> str:
    return ''.join(char if char.isspace() else _fold(char) for char in (text or ''))


def _clean_for_small_talk(text: str) -> str:
    return ' '.join(_fold(text or '').strip(' .?!,~').split())


def classify_small_talk(text: str) -> str | None:
    """Return small-talk kind when the entire message is conversational small talk, else None."""
    clean = _clean_for_small_talk(text)
    if not clean or len(clean) > 80:
        return None
    if _LAUGH_RE.fullmatch(clean):
        return 'LAUGH'
    stripped = _TRAILING_EMOTICON_RE.sub('', clean).strip(' .?!,~')
    if not stripped:
        return None
    if _LAUGH_RE.fullmatch(stripped):
        return 'LAUGH'
    for kind, pattern in _KIND_PATTERNS:
        if pattern.fullmatch(stripped):
            return kind
    return None


def strip_leading_courtesy(text: str) -> str | None:
    """Strip a leading greeting, thanks, or acknowledgement prefix when a real question follows."""
    if not isinstance(text, str) or not text.strip():
        return None
    parts, offsets = [], []
    for index, char in enumerate(text):
        part = char if char.isspace() else _fold(char)
        parts.append(part)
        offsets.extend([index] * len(part))
    folded = ''.join(parts)
    if not folded:
        return None
    match = _COURTESY_GREETING_THANKS_RE.match(folded) or _COURTESY_ACK_RE.match(folded)
    if not match:
        return None
    start = offsets[match.start(1)]
    remainder = text[start:].strip()
    if len(remainder.split()) < 2:
        return None
    return remainder


def _pick_template(templates: tuple[str, ...], session_id: str, norm: str) -> str:
    digest = hashlib.sha1(f'{session_id}|{norm}'.encode('utf-8')).hexdigest()
    return templates[int(digest, 16) % len(templates)]


def _generic_suggestions() -> list[dict[str, str]]:
    return [
        {'id': 'price_fpt', 'label': 'Giá FPT hôm nay', 'reply': 'Giá FPT hôm nay'},
        {'id': 'companies', 'label': 'Bạn có bao nhiêu mã có thể xem?', 'reply': 'Bạn có bao nhiêu mã có thể xem?'},
        {'id': 'help', 'label': 'Bạn làm được gì?', 'reply': 'Bạn làm được gì?'},
    ]


def _company_suggestions(company: str) -> list[dict[str, str]]:
    return [
        {'id': f'price_{company.lower()}', 'label': f'Giá {company} hôm nay', 'reply': f'Giá {company} hôm nay'},
        {'id': f'news_{company.lower()}', 'label': f'Tin tức {company} mới nhất', 'reply': f'Tin tức {company} mới nhất'},
        {'id': f'info_{company.lower()}', 'label': f'Thông tin công ty {company}', 'reply': f'Thông tin công ty {company}'},
    ]


def suggestions_for(scope: dict | None, kind: str) -> list[dict[str, str]]:
    """Return clickable follow-up suggestions (<= 3) tailored to scope and small-talk kind."""
    if kind == 'GOODBYE':
        return []
    if kind == 'COMPLAINT':
        return [
            {'id': 'source', 'label': 'Xem nguồn', 'reply': 'Nguồn đâu?'},
            {'id': 'help', 'label': 'Bạn làm được gì?', 'reply': 'Bạn làm được gì?'},
        ]
    companies = [c for c in ((scope or {}).get('companies') or []) if isinstance(c, str) and c.strip()]
    if len(companies) == 1:
        return _company_suggestions(companies[0].upper())[:3]
    return _generic_suggestions()[:3]


def refusal_suggestions(question: str, scope: dict | None) -> list[dict[str, str]]:
    """Return helpful alternative suggestions when refusing advice or out-of-scope queries."""
    known = set(TICKERS) | set(registered_symbols())
    tokens = re.findall(r'\b[A-Za-z]{3,5}\b', question or '')
    found = []
    for tok in tokens:
        up = tok.upper()
        if up in known and up not in found:
            found.append(up)
    if not found:
        found = [c.upper() for c in ((scope or {}).get('companies') or []) if isinstance(c, str) and c.strip()]
    if len(found) == 1:
        c = found[0]
        return [
            {'id': f'info_{c.lower()}', 'label': f'Thông tin công ty {c}', 'reply': f'Thông tin công ty {c}'},
            {'id': f'trend_{c.lower()}', 'label': f'Xu hướng giá {c}', 'reply': f'Xu hướng giá {c}'},
            {'id': f'news_{c.lower()}', 'label': f'Tin tức {c} mới nhất', 'reply': f'Tin tức {c} mới nhất'},
        ]
    return _generic_suggestions()[:3]


def small_talk_reply(
    question: str,
    session_id: str,
    context: dict | None,
    *,
    pending_clarification: bool = False,
) -> dict | None:
    """Return a structured small-talk response dict or None if the message is not small talk."""
    kind = classify_small_talk(question)
    if kind is None:
        return None
    if pending_clarification and kind in ('ACK', 'COMPLAINT', 'LAUGH'):
        return None
    norm = _clean_for_small_talk(question)
    message = _pick_template(_TEMPLATES[kind], str(session_id or ''), norm)
    if kind == 'GREETING':
        tod = _TIME_OF_DAY_RE.search(norm)
        if tod:
            second = message.split('!', 1)[1].strip() if '!' in message else message
            message = f'Chào buổi {_TOD_LABELS[tod.group(1)]}! {second}'
    scope = copy.deepcopy(context or {})
    b1_decision = 'GREETING' if kind == 'GREETING' else 'SMALL_TALK'
    reason_code = 'GREETING' if kind == 'GREETING' else f'SMALL_TALK_{kind}'
    return dict(
        request_id=str(uuid.uuid4()),
        query_id=None,
        execution_mode='LIVE',
        b1_decision=b1_decision,
        status='GREETING',
        reason_code=reason_code,
        message=message,
        scope=scope,
        evidence_pack=None,
        errors=[],
        clarification_options=[],
        presentation={'sources': 'HIDDEN'},
        suggestions=suggestions_for(scope, kind),
    )
