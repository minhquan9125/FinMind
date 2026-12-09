"""General system-capability, supported-ticker, and data-coverage question handling.

Catches meta-questions about FinMind itself (supported companies/sectors, what the
assistant can do, and what data sources/freshness are available) so they are never
misrouted into stale-context BCTC metric clarifications. Strict negative guards keep
company-specific queries, investment-advice refusals, source-reference follow-ups,
and stock-screening queries untouched.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import date, datetime, timedelta
import json
import logging
import re
import uuid

from ..b1_answering.core.policy import PolicyError
from ..b1_answering.providers.gemini import GeminiError
from .hybrid_router.decision_engine import DEFAULT_COMPANIES
from .input_normalization import registered_symbols
from .retrieval_flow.history import VIETNAM
from .retrieval_flow.intent import TICKERS, _fold

logger = logging.getLogger(__name__)

NLU_TIMEOUT_SECONDS = 10.0
_NLU_ACTIONS = frozenset({
    'COMPANIES', 'CAPABILITIES', 'DATA_COVERAGE',
    'PRICE', 'NEWS', 'ANALYSIS', 'COMPANY_OVERVIEW',
    'OUT_OF_SCOPE', 'CLARIFY',
})
_NLU_SECTORS = frozenset({'ALL', 'BANK', 'TECH'})
_NLU_SCHEMA = {
    'type': 'object',
    'properties': {
        'action': {'type': 'string', 'enum': sorted(_NLU_ACTIONS)},
        'sector': {'type': 'string', 'enum': sorted(_NLU_SECTORS)},
        'symbol': {'type': ['string', 'null']},
    },
    'required': ['action', 'sector', 'symbol'],
}
_NLU_PROMPT = (
    'Bạn là bộ phân loại ý định (NLU) cho trợ lý tài chính chứng khoán Việt Nam FinMind. '
    'Chỉ phân loại câu hỏi của người dùng vào đúng 1 action trong schema JSON, KHÔNG trả lời nội dung:\n'
    '- COMPANIES: hỏi hệ thống hỗ trợ/có bao nhiêu/những mã cổ phiếu, công ty, ngân hàng hay mã công nghệ nào '
    '(kể cả nói tự nhiên kiểu "ở đây xem được mấy con", "web có hỗ trợ mã bank nào không"). Đặt sector=BANK nếu hỏi riêng ngân hàng, TECH nếu hỏi riêng công nghệ, còn lại ALL.\n'
    '- CAPABILITIES: hỏi FinMind là gì, làm được gì, dùng ra sao, mới vào nên hỏi gì, ví dụ câu hỏi.\n'
    '- DATA_COVERAGE: CHỈ dùng khi hỏi chung về nguồn dữ liệu hoặc kho dữ liệu của toàn hệ thống FinMind (KHÔNG nhắc mã hay tên công ty cụ thể). Nếu người dùng hỏi "dữ liệu/thông tin mới nhất về FPT" hoặc về 1 mã cụ thể thì KHÔNG chọn DATA_COVERAGE mà chọn ANALYSIS hoặc NEWS kèm symbol.\n'
    '- PRICE: hỏi giá hiện tại/trong phiên của 1 mã cụ thể (ví dụ "giá Vietcombank lúc này sao rồi"). Điền symbol là mã 3 chữ cái (VD: VCB).\n'
    '- NEWS: hỏi tin tức gần đây của 1 mã cụ thể (ví dụ "FPT dạo này có tin gì hot"). Điền symbol.\n'
    '- ANALYSIS: hỏi đánh giá/tình hình hoạt động/làm ăn/nhận định tổng quan của 1 mã cụ thể (ví dụ "FPT dạo này làm ăn ổn không"). Điền symbol.\n'
    '- COMPANY_OVERVIEW: hỏi giới thiệu/tổng quan về 1 công ty cụ thể. Điền symbol.\n'
    '- OUT_OF_SCOPE: hỏi khuyến nghị mua/bán, dự báo giá, giá mục tiêu, phím hàng, hoặc chủ đề hoàn toàn ngoài tài chính doanh nghiệp (thời tiết, nấu ăn, viết code...).\n'
    '- CLARIFY: câu hỏi thực sự mơ hồ, thiếu chỉ tiêu tài chính hoặc thiếu mã công ty cần hỏi lại.\n'
    'Lưu ý quan trọng: nếu câu hỏi đang hỏi chung về hệ thống (COMPANIES/CAPABILITIES/DATA_COVERAGE) thì KHÔNG lấy mã từ context cũ.'
)


async def classify_with_llm(provider, budget, question: str, *, context: dict | None = None,
                            timeout: float = NLU_TIMEOUT_SECONDS) -> dict | None:
    """Semantic NLU fallback using the configured LLM when deterministic rules could not classify a natural question."""
    if provider is None or budget is None:
        return None
    ctx_companies = [c for c in ((context or {}).get('companies') or []) if isinstance(c, str)][:3]
    payload_in = {'question': question, 'previous_companies': ctx_companies}
    body = {
        'systemInstruction': {'parts': [{'text': _NLU_PROMPT}]},
        'contents': [{'role': 'user', 'parts': [{'text': json.dumps(payload_in, ensure_ascii=False)}]}],
        'generationConfig': {
            'temperature': 0,
            'maxOutputTokens': 256,
            'responseMimeType': 'application/json',
            'responseJsonSchema': _NLU_SCHEMA,
        },
    }

    async def _call():
        budget.check_daily_budget()
        ticket = budget.reserve(await provider.count_tokens(body))
        generated = await provider.generate(body)
        try:
            budget.settle(ticket, generated.get('usage'))
        except PolicyError:
            pass
        return generated

    try:
        generated = await asyncio.wait_for(_call(), timeout)
    except (TimeoutError, PolicyError, GeminiError) as exc:
        logger.debug('system_nlu_fallback_skipped (%s)', type(exc).__name__)
        return None
    except Exception as exc:
        logger.debug('system_nlu_fallback_error (%s)', type(exc).__name__)
        return None

    raw = (generated or {}).get('payload')
    if not isinstance(raw, dict):
        return None
    action = raw.get('action')
    if action not in _NLU_ACTIONS:
        return None
    sector = raw.get('sector') if raw.get('sector') in _NLU_SECTORS else 'ALL'
    symbol = raw.get('symbol')
    if isinstance(symbol, str):
        symbol = symbol.strip().upper()
        if not re.fullmatch(r'[A-Z]{3}', symbol):
            symbol = None
    else:
        symbol = None
    return {'action': action, 'sector': sector, 'symbol': symbol}

# Hard exclusions: questions with any of these belong to financial retrieval,
# screening, advice refusal, or previous-turn source follow-ups.
_EXCLUDE = re.compile(
    r'\b(?:'
    r'cong ty con|cong ty lien ket|lien ket|co dong|hdqt|hoi dong quan tri|ban lanh dao|chu tich|tong giam doc|nhan su|thu lao|'
    r'phien|chi tieu|doanh thu|loi nhuan|tai san|no phai tra|von chu so huu|dong tien|von hoa|'
    r'khoi luong|volume|thanh khoan|dong cua|mo cua|bien do|niem yet bo sung|'
    r'loc|sang loc|tang|giam|cao nhat|thap nhat|lon nhat|nho nhat|ky luc|trung binh|average|tot nhat|manh nhat|yeu nhat|rsi|sma|roe|roa|pe|pb|eps|'
    r'so sanh|chenh lech|bien dong|xu huong|'
    r'nen mua|nen ban|mua ma nao|ban ma nao|chon ma nao|khuyen nghi|tu van|du bao|du doan|gia muc tieu|dau tu vao|all in|margin|'
    r'cau truoc|vua roi|vua tra loi|so lieu nay|bai nay|bai bao nay|tin nay|tom tat cuoc chat'
    r')\b'
)

_SECTOR_BANK = re.compile(r'\b(?:ngan hang|bank)\b')
_SECTOR_TECH = re.compile(r'\b(?:cong nghe|vien thong|tech)\b')

_BANK_TICKERS = frozenset({'ACB', 'BID', 'CTG', 'HDB', 'LPB', 'MBB', 'SHB', 'SSB', 'STB', 'TCB', 'VCB', 'VIB', 'VPB'})
_TECH_TICKERS = frozenset({'CMG', 'ELC', 'FPT', 'ICT', 'ITD'})

_COMPANY_TARGET = re.compile(
    r'\b(?:ma co phieu|ma chung khoan|ma ck|ma cp|co phieu|cong ty|doanh nghiep|ngan hang|ma)\b'
)
_COMPANY_CUE = re.compile(
    r'\b(?:bao nhieu|may|nhung|danh sach|liet ke|ho tro|co the xem|xem duoc|tra cuu duoc|'
    r'hien co|co nhung|co cac|co ma nao|gom nhung|gom cac|duoc ho tro)\b'
)

_CAPABILITY_PATTERNS = (
    re.compile(r'\b(?:ban|finmind|he thong|bot|tro ly|ung dung|app)\b.*\b(?:lam duoc|co the lam|giup duoc|ho tro|dung de|la gi|chuc nang|tinh nang)\b'),
    re.compile(r'\b(?:toi|minh|em|anh|chi|nguoi dung)\b.*\b(?:co the hoi|hoi duoc|xem duoc|tra cuu duoc|lam duoc)\b.*\b(?:gi|nhung gi|nhu the nao|ra sao)\b'),
    re.compile(r'\b(?:co|gom)\s+(?:nhung|cac)?\s*(?:chuc nang|tinh nang)\b.*\b(?:gi|nao)\b'),
    re.compile(r'\b(?:chuc nang|tinh nang)\s+(?:chinh|la gi|gom gi|co gi|nao)\b'),
    re.compile(r'\b(?:huong dan su dung|huong dan dung|cach su dung|cach dung|cach hoi|vi du cau hoi|goi y cau hoi|giup toi bat dau)\b'),
    re.compile(r'^(?:huong dan|chuc nang|tinh nang|finmind la gi|ban la ai|ban la gi|hoi gi bay gio|hoi duoc gi|lam duoc gi|co the hoi gi)$'),
)

_COVERAGE_PATTERNS = (
    re.compile(r'\b(?:du lieu|kho du lieu|bao cao|bang gia)\b.*\b(?:lay tu dau|nguon nao|tu dau|gom nhung gi|co nhung gi|co gi|cap nhat den|den ngay nao|moi nhat la|den nam nao|nhung nam nao)\b'),
    re.compile(r'\b(?:ban|finmind|he thong)\b.*\b(?:co nhung du lieu|co du lieu|dung nguon du lieu|lay du lieu tu dau)\b'),
    re.compile(r'\b(?:nguon du lieu)\b.*\b(?:cua ban|cua finmind|cua he thong|la gi|gom gi)\b'),
)


def _mentions_specific_company(norm: str) -> bool:
    from ..market_data.universe import BACKGROUND_SYMBOLS
    known = set(TICKERS) | set(registered_symbols()) | set(BACKGROUND_SYMBOLS) | {'CTR', 'MSN', 'NLG', 'SSI', 'VNM', 'HPG', 'MWG', 'VIC', 'VHM'}
    tokens = {tok.upper() for tok in re.findall(r'\b[a-z]{3,4}\b', norm)}
    if tokens & known:
        return True
    for alias in DEFAULT_COMPANIES:
        if len(alias) > 3 and re.search(r'\b' + re.escape(alias) + r'\b', norm):
            return True
    return False


def classify_system_question(text: str) -> dict | None:
    """Return {'kind': 'COMPANIES'|'CAPABILITIES'|'DATA_COVERAGE', ...} or None."""
    norm = _fold(text).strip(' .?!')
    if not norm or len(norm) > 160:
        return None
    if _EXCLUDE.search(norm) or _mentions_specific_company(norm):
        return None

    # 1. Explicit supported-companies / ticker-list / sector-list questions.
    if _COMPANY_TARGET.search(norm) and _COMPANY_CUE.search(norm):
        matched_companies = bool(
            re.search(r'\b(?:bao nhieu|may)\s+(?:ma|co phieu|cong ty|doanh nghiep|ngan hang)\b', norm)
            or re.search(r'\b(?:nhung|cac|danh sach|liet ke)\s+(?:ma|co phieu|cong ty|doanh nghiep|ngan hang)\b', norm)
            or re.search(r'\b(?:ma|co phieu|cong ty|doanh nghiep|ngan hang)\b.*\b(?:nao|co the xem|xem duoc|ho tro|tra cuu duoc)\b', norm)
            or re.search(r'\b(?:ho tro|co the xem|xem duoc|tra cuu duoc|hien co|gom)\b.*\b(?:ma|co phieu|cong ty|doanh nghiep|ngan hang)\b', norm)
            or re.fullmatch(r'(?:co )?(?:bao nhieu|may|nhung|danh sach|liet ke)?\s*(?:ma|ma co phieu|ma ck|ma cp|co phieu|cong ty)(?:\s+nao)?', norm)
        )
        if matched_companies:
            sector = None
            if _SECTOR_BANK.search(norm) and not _SECTOR_TECH.search(norm):
                sector = 'BANK'
            elif _SECTOR_TECH.search(norm) and not _SECTOR_BANK.search(norm):
                sector = 'TECH'
            return {'kind': 'COMPANIES', 'sector': sector}

    # 2. Data coverage / sources / freshness questions about FinMind as a whole.
    if any(p.search(norm) for p in _COVERAGE_PATTERNS):
        return {'kind': 'DATA_COVERAGE'}

    # 3. Capabilities / help / how-to-use questions.
    if any(p.search(norm) for p in _CAPABILITY_PATTERNS):
        return {'kind': 'CAPABILITIES'}

    return None


async def _collect_inventory(retriever, prices) -> dict:
    report_symbols, price_symbols = [], []
    latest_price_date = None

    lookup = getattr(retriever, 'corpus_companies', None)
    if callable(lookup):
        try:
            report_symbols = sorted(await asyncio.wait_for(lookup(), 5))
        except Exception:
            report_symbols = []

    if prices is not None:
        try:
            price_symbols = sorted(await asyncio.wait_for(prices.symbols(), 5))
        except Exception:
            price_symbols = []
        # Sample latest stored date without heavy full-table scans when a store is attached.
        store = getattr(prices, 'store', None)
        if store is not None and price_symbols:
            try:
                today = datetime.now(VIETNAM).date()
                sample_sym = 'VCB' if 'VCB' in price_symbols else price_symbols[0]
                bars = await asyncio.wait_for(
                    store.bars(sample_sym, today - timedelta(days=30), today + timedelta(days=1)), 3
                )
                if bars:
                    latest_price_date = bars[-1]['date']
            except Exception:
                latest_price_date = None

    all_symbols = sorted(set(report_symbols) | set(price_symbols))
    if not all_symbols:
        all_symbols = sorted(set(TICKERS) | set(registered_symbols()))
    return {
        'report_symbols': report_symbols,
        'price_symbols': price_symbols,
        'all_symbols': all_symbols,
        'latest_price_date': latest_price_date,
    }


async def answer_system_question(info: dict, *, retriever, prices, budget, context=None) -> dict:
    """Build a deterministic, grounded answer for a system/meta question."""
    kind = info['kind']
    inv = await _collect_inventory(retriever, prices)
    report_symbols = inv['report_symbols']
    price_symbols = inv['price_symbols']
    all_symbols = inv['all_symbols']

    if kind == 'COMPANIES':
        sector = info.get('sector')
        if sector == 'BANK':
            banks = [s for s in all_symbols if s in _BANK_TICKERS]
            draft = (
                f'Trong {len(all_symbols)} mã có dữ liệu đầy đủ của FinMind, có **{len(banks)} mã ngân hàng**: '
                f'{", ".join(banks)}.\n'
                f'Toàn bộ {len(all_symbols)} mã hỗ trợ đầy đủ (BCTC, BCTN, lịch sử giá): {", ".join(all_symbols)}.\n\n'
                'Bạn muốn tra cứu mã nào?'
            )
        elif sector == 'TECH':
            techs = [s for s in all_symbols if s in _TECH_TICKERS]
            draft = (
                f'Trong {len(all_symbols)} mã có dữ liệu đầy đủ của FinMind, có **{len(techs)} mã công nghệ – viễn thông**: '
                f'{", ".join(techs)}.\n'
                f'Toàn bộ {len(all_symbols)} mã hỗ trợ đầy đủ (BCTC, BCTN, lịch sử giá): {", ".join(all_symbols)}.\n\n'
                'Bạn muốn tra cứu mã nào?'
            )
        elif report_symbols and price_symbols and report_symbols == price_symbols:
            banks = [s for s in report_symbols if s in _BANK_TICKERS]
            techs = [s for s in report_symbols if s in _TECH_TICKERS]
            other = [s for s in report_symbols if s not in _BANK_TICKERS and s not in _TECH_TICKERS]
            lines = [
                f'Hiện tại FinMind có đầy đủ dữ liệu (BCTC, BCTN và lịch sử giá) cho **{len(report_symbols)} mã cổ phiếu**: '
                f'{", ".join(report_symbols)}.'
            ]
            if banks:
                lines.append(f'• Ngân hàng ({len(banks)} mã): {", ".join(banks)}')
            if techs:
                lines.append(f'• Công nghệ – Viễn thông ({len(techs)} mã): {", ".join(techs)}')
            if other:
                lines.append(f'• Nhóm khác ({len(other)} mã): {", ".join(other)}')
            lines.append(
                '\nNgoài ra, hệ thống có thể tra cứu giá trong phiên (ENTRADE) và một số tin tức đã nạp của các mã phổ biến khác. '
                'Bạn muốn xem thông tin của mã nào?'
            )
            draft = '\n'.join(lines)
        else:
            parts = []
            if report_symbols:
                parts.append(f'• Báo cáo tài chính / BCTN ({len(report_symbols)} mã): {", ".join(report_symbols)}.')
            if price_symbols:
                parts.append(f'• Lịch sử giá giao dịch ({len(price_symbols)} mã): {", ".join(price_symbols)}.')
            if not parts:
                parts.append(f'• Danh sách mã hỗ trợ ({len(all_symbols)} mã): {", ".join(all_symbols)}.')
            draft = (
                f'Hiện tại FinMind hỗ trợ tra cứu {len(all_symbols)} mã cổ phiếu trong kho dữ liệu:\n'
                + '\n'.join(parts)
                + '\n\nBạn muốn xem thông tin của mã nào?'
            )
        reason = 'SUPPORTED_COMPANIES'

    elif kind == 'DATA_COVERAGE':
        latest_line = (
            f' (cập nhật gần nhất trong DB tới ngày {inv["latest_price_date"]:%d/%m/%Y}, kèm giá trong phiên 1 phút từ ENTRADE)'
            if inv['latest_price_date']
            else ' (kèm giá trong phiên 1 phút từ ENTRADE)'
        )
        draft = (
            f'Kho dữ liệu hiện tại của FinMind phủ đầy đủ **{len(all_symbols)} mã**: {", ".join(all_symbols)}, gồm:\n'
            '• **Báo cáo tài chính (BCTC) & Báo cáo thường niên (BCTN):** trích xuất và đối chiếu nguồn gốc (kèm mã hash kiểm chứng).\n'
            f'• **Giá cổ phiếu & chỉ báo kỹ thuật (SMA20, SMA50, RSI14):** lịch sử giao dịch hằng ngày trong cơ sở dữ liệu{latest_line}.\n'
            '• **Đồ thị tri thức doanh nghiệp:** lãnh đạo, HĐQT, công ty con/liên kết.\n'
            '• **Tin tức doanh nghiệp đã nạp:** phục vụ tra cứu và tổng hợp diễn biến.\n\n'
            'Bạn muốn kiểm tra chi tiết cho mã nào?'
        )
        reason = 'SYSTEM_DATA_COVERAGE'

    else:  # CAPABILITIES
        draft = (
            f'FinMind là trợ lý nghiên cứu tài chính có trích dẫn nguồn, hiện hỗ trợ đầy đủ **{len(all_symbols)} mã** '
            f'({", ".join(all_symbols)}). Bạn có thể hỏi:\n'
            '1. **Giá cổ phiếu & thống kê:** *"Giá FPT hôm nay"*, *"Giá cao nhất của VCB trong 5 phiên gần nhất"*, *"Xu hướng giá MBB"*.\n'
            '2. **Báo cáo tài chính & so sánh:** *"Doanh thu thuần FPT năm 2024"*, *"So sánh lợi nhuận sau thuế VCB và BID năm 2024"*.\n'
            '3. **Báo cáo thường niên & lãnh đạo:** *"Ai là Chủ tịch FPT?"*, *"Công ty con của FPT theo BCTN"*.\n'
            '4. **Tin tức & phân tích tổng hợp:** *"Phân tích TCB"*, *"Tin mới nhất về FPT"*.\n'
            '5. **Lọc cổ phiếu & tổng hợp phiên chat:** *"Lọc mã có RSI thấp"*, *"Tóm tắt cuộc chat"*.\n\n'
            'Lưu ý: FinMind cung cấp dữ liệu và nhận định dữ kiện có điều kiện từ nguồn đã kiểm chứng; '
            'không đưa khuyến nghị mua/bán cá nhân hóa, tỷ trọng vốn, giá mục tiêu hay cam kết lợi nhuận.'
        )
        reason = 'SYSTEM_CAPABILITIES'

    return dict(
        request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
        b1_decision=reason, status='EVIDENCE_READY', reason_code=reason,
        message=draft, scope=copy.deepcopy(context or {}), evidence_pack=None, errors=[],
        presentation={'sources': 'HIDDEN'},
        answering={
            'status': 'DRAFT_READY', 'reason_code': reason, 'draft': draft,
            'claims': [], 'citations': [], 'cautions': [], 'budget': budget.snapshot(),
            'manifest': {'mode': 'B1', 'response_mode': reason,
                         'components': {'gemini': False, 'citation_binding': False,
                                        'b3_evidence_gate': False, 'b3_answer_verification': False}},
            'trace': [{'event': reason.lower(), 'count': len(all_symbols)}],
        },
    )
