"""AI-first routing, multi-source retrieval, and analyst-grade grounded synthesis for live web chat.

Architecture:
1. AI Router & Planner (`plan_turn_with_ai`): Uses the configured LLM (Gemini -> OpenAI failover)
   with conversation history to classify intent, resolve follow-ups, extract tickers/periods,
   and select multiple FinMind data sources without rigid slot-clarification blocks.
2. Parallel Multi-Source Collector (`collect_multi_source_bundle`): Fetches verified evidence
   concurrently across BCTC statement tables (with exact Python Decimal YoY & margin pre-computation),
   BCTN annual reports, Neo4j Knowledge Graph, Live/Historical Price & Technical Indicators,
   Financial Health peer benchmarks, Stored News, and Company Profiles.
3. Grounded AI Analyst Synthesizer (`synthesize_analyst_answer`): Synthesizes a structured,
   insightful Vietnamese financial response (Markdown headings, comparison tables, plain-language
   explanations) bound strictly to `[1], [2], ...` corpus citations.
"""
from __future__ import annotations

import asyncio
import copy
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import logging
import re
import uuid
from typing import Any

from ..b1_answering.core.policy import PolicyError
from ..b1_answering.evidence.citations import prepare_evidence
from ..b1_answering.providers.failover import FailoverProvider, generate_budgeted
from ..b1_answering.providers.gemini import GeminiError
from ..core.usage_tracking import stage
from ..documents.repository import resolve_result_rows
from .hybrid_router.decision_engine import DEFAULT_COMPANIES, SessionScope
from .input_normalization import registered_symbols
from .retrieval_flow.intent import TICKERS, _fold

logger = logging.getLogger(__name__)

PROMPT_VERSION = "ai-analyst-v2"

FULL_DATA_TICKERS = ("BID", "CMG", "CTG", "ELC", "FPT", "ICT", "ITD", "MBB", "TCB", "VCB")

INTENT_ENUM = [
    "FINANCIAL_DEEP",
    "SEGMENT_OR_REPORT",
    "ORG_AND_GRAPH",
    "PRICE_AND_TECHNICAL",
    "NEWS_AND_EVENTS",
    "COMPANY_OVERVIEW",
    "INVESTMENT_EVALUATION",
    "CONCEPT_EXPLANATION",
    "SCREENING",
    "SYSTEM_META",
    "OUT_OF_SCOPE",
    "CLARIFY",
]

SOURCE_ENUM = [
    "BCTC_DB",
    "BCTN",
    "GRAPH",
    "PRICE_AND_INDICATORS",
    "FINANCIAL_HEALTH",
    "NEWS",
    "COMPANY_PROFILE",
]

RESPONSE_DEPTH_ENUM = ["CONCISE", "STANDARD", "DEEP"]
METRIC_FOCUS_ENUM = ["ALL", "REVENUE", "PROFIT", "BALANCE_SHEET", "CASH_FLOW", "RATIOS"]
OUT_OF_SCOPE_ENUM = ["NONE", "INVESTMENT_ADVICE", "NON_FINANCE"]

PLANNER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": INTENT_ENUM},
        "response_depth": {"type": "string", "enum": RESPONSE_DEPTH_ENUM},
        "companies": {"type": "array", "items": {"type": "string"}},
        "periods": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "string", "enum": SOURCE_ENUM}},
        "metric_focus": {"type": "string", "enum": METRIC_FOCUS_ENUM},
        "bctn_query": {"type": "string"},
        "news_query": {"type": "string"},
        "person_name": {"type": "string"},
        "out_of_scope_kind": {"type": "string", "enum": OUT_OF_SCOPE_ENUM},
        "clarify_question": {"type": "string"},
    },
    "required": [
        "intent",
        "response_depth",
        "companies",
        "periods",
        "sources",
        "metric_focus",
        "bctn_query",
        "news_query",
        "person_name",
        "out_of_scope_kind",
        "clarify_question",
    ],
    "additionalProperties": False,
}

PLANNER_SYSTEM_PROMPT = (
    "Bạn là AI Router & Query Planner cho nền tảng phân tích tài chính FinMind (chứng khoán Việt Nam).\n"
    "Nhiệm vụ: Đọc câu hỏi hiện tại + lịch sử hội thoại gần nhất và lập kế hoạch truy xuất dữ liệu JSON.\n\n"
    "QUY TẮC QUAN TRỌNG:\n"
    "1. ĐỘ SÂU PHẢN HỒI (`response_depth`) — ĐÚNG TRỌNG TÂM, KHÔNG LẤY DƯ NGUỒN:\n"
    "   - `'CONCISE'`: Dùng cho câu hỏi NGẮN GỌN, tra cứu thẳng 1 thông tin / 1 chỉ tiêu / 1 nhóm chỉ tiêu cơ bản mà KHÔNG yêu cầu phân tích sâu "
    "(VD: 'Giá FPT hiện tại', 'FPT giá bao nhiêu', 'lợi nhuận của FPT', 'doanh thu VCB 2025', 'Chủ tịch FPT là ai', 'EPS FPT', 'tin mới FPT'). "
    "Khi chọn `'CONCISE'`, CHỈ lấy tối thiểu 1–2 nguồn trực tiếp nhất (VD hỏi giá -> `['PRICE_AND_INDICATORS']`; hỏi lợi nhuận/doanh thu ngắn -> `['BCTC_DB']`; "
    "hỏi lãnh đạo -> `['GRAPH', 'BCTN']`; hỏi tin mới -> `['NEWS']`). TUYỆT ĐỐI KHÔNG kéo thêm nguồn phụ không được hỏi!\n"
    "   - `'STANDARD'`: Dùng cho câu hỏi nhiều vế, hỏi nguyên nhân ('vì sao'), cơ cấu ('đến từ mảng nào'), phân tích ('phân tích giá FPT'), so sánh 2 mã, hoặc hỏi góc nhìn đầu tư ('có nên mua FPT không').\n"
    "   - `'DEEP'`: Dùng khi người dùng yêu cầu phân tích chuyên sâu/chi tiết ('phân tích chi tiết...', 'báo cáo đầy đủ...') HOẶC gõ câu nối tiếp yêu cầu đào sâu ('chi tiết hơn', 'rõ hơn', 'phân tích kỹ hơn').\n"
    "2. KHÔNG HỎI LẠI CỨNG NHẮC (`CLARIFY`) khi người dùng hỏi nhóm chỉ tiêu rộng như 'lợi nhuận FPT', 'doanh thu FPT 2025', 'tài sản VCB': "
    "chọn `FINANCIAL_DEEP` để trả lời luôn. CHỈ chọn `CLARIFY` khi câu hỏi cần một doanh nghiệp cụ thể nhưng hoàn toàn không có tên/mã công ty cả trong câu hỏi lẫn ngữ cảnh hội thoại.\n"
    "3. KẾ THỪA ĐÚNG NGỮ CẢNH CÂU LIỀN TRƯỚC & KHÔNG KẾ THỪA NHẦM SANG CÂU TOÀN THỊ TRƯỜNG:\n"
    "   - Khi người dùng gõ 'chi tiết hơn', 'rõ hơn', 'kỹ hơn': PHẢI bám vào ĐÚNG chủ đề của `last_user_question` / `active_topic` ngay liền trước (VD câu liền trước hỏi 'Giá FPT hiện tại', câu này gõ 'chi tiết hơn' -> giữ `intent='PRICE_AND_TECHNICAL'`, `response_depth='DEEP'`, `companies=['FPT']`, KHÔNG quay lại câu BCTC cũ trước đó!).\n"
    "   - Khi câu trước hỏi 'cơ cấu tổ chức FPT', câu sau hỏi 'có những ai' -> `intent='ORG_AND_GRAPH'`, `companies=['FPT']`.\n"
    "   - NGƯỢC LẠI, khi người dùng hỏi chọn mã / chọn ngành trên toàn thị trường ('mã nào ngon', 'mã ngành nào ngon', 'ngành nào triển vọng', 'cổ phiếu nào tăng trưởng tốt', 'nên đầu tư mã nào'): "
    "TUYỆT ĐỐI KHÔNG kế thừa `active_companies` cũ! Phải để `companies=[]` và chọn `intent='INVESTMENT_EVALUATION'` hoặc `'SCREENING'` để so sánh toàn bộ danh mục 10 mã & 2 nhóm ngành trong DB.\n"
    "4. PHÂN LOẠI `intent` & CHỌN `sources`:\n"
    "   - `FINANCIAL_DEEP`: doanh thu, lợi nhuận, chi phí, tài sản, nợ, vốn chủ, dòng tiền, ROE/ROA/EPS/NIM. (`CONCISE`: `['BCTC_DB']`; `STANDARD`/`DEEP`: `['BCTC_DB', 'FINANCIAL_HEALTH', 'BCTN']`).\n"
    "   - `SEGMENT_OR_REPORT`: doanh thu/lợi nhuận đến từ mảng nào, cơ cấu theo khối/thị trường, thuyết minh, chiến lược, kế hoạch, rủi ro. (`sources=['BCTN', 'BCTC_DB']`, viết `bctn_query` sát chủ đề).\n"
    "   - `ORG_AND_GRAPH`: cơ cấu tổ chức, HĐQT, ban lãnh đạo, chủ tịch, TGĐ, cổ đông / sở hữu cổ phần, công ty con/liên kết, đối tác chiến lược (KHÔNG nhầm với giá cổ phiếu!). (`sources=['GRAPH', 'BCTN']`).\n"
    "   - `PRICE_AND_TECHNICAL`: giá cổ phiếu (`CONCISE`: `['PRICE_AND_INDICATORS']`) hoặc phân tích giá / kỹ thuật RSI, SMA, MACD, xu hướng (`STANDARD`/`DEEP`: `['PRICE_AND_INDICATORS', 'NEWS']`).\n"
    "   - `NEWS_AND_EVENTS`: tin tức, sự kiện doanh nghiệp/thị trường. (`CONCISE`: `['NEWS']`; `STANDARD`/`DEEP`: `['NEWS', 'PRICE_AND_INDICATORS']`).\n"
    "   - `COMPANY_OVERVIEW`: giới thiệu/tóm tắt tổng quan công ty hoặc câu gộp nhiều mảng.\n"
    "   - `INVESTMENT_EVALUATION`: mọi câu hỏi 'tôi muốn đầu tư...', 'có nên mua/bán [MÃ] không?', 'mã ngành nào ngon', 'đánh giá triển vọng đầu tư'. KHÔNG ĐƯỢC CHẶN vào `OUT_OF_SCOPE`!\n"
    "   - `CONCEPT_EXPLANATION`: giải thích khái niệm tài chính ('Doanh thu giảm trừ là gì', 'NIM là gì').\n"
    "   - `SCREENING`: lọc/xếp hạng các mã theo tiêu chí cụ thể ('ngân hàng nào ROE cao nhất').\n"
    "   - `SYSTEM_META`: hỏi FinMind hỗ trợ bao nhiêu mã, nguồn dữ liệu của hệ thống FinMind.\n"
    "   - `OUT_OF_SCOPE`: CHỈ dùng cho câu hỏi hoàn toàn ngoài tài chính - chứng khoán (`out_of_scope_kind='NON_FINANCE'`, VD: nấu ăn, thời tiết, bóng đá).\n"
    "5. CHUẨN HÓA MÃ & KỲ:\n"
    "   - `companies`: mã chứng khoán viết hoa (Vietcombank -> VCB, Techcombank -> TCB, VietinBank -> CTG, BIDV -> BID, MBBank -> MBB, CMC -> CMG, Elcom -> ELC, FPT -> FPT).\n"
    "   - `periods`: `'YYYY'` cho cả năm (VD `'2025'`) hoặc `'YYYY-Q1'..'YYYY-Q4'` cho quý. Để `[]` nếu không nêu kỳ cụ thể.\n"
    "   - 10 mã có dữ liệu BCTC/BCTN/Graph chuyên sâu: BID, CMG, CTG, ELC, FPT, ICT, ITD, MBB, TCB, VCB."
)

SYNTHESIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer_markdown": {"type": "string"},
        "cited_sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer_markdown", "cited_sources"],
    "additionalProperties": False,
}

SYNTHESIS_SYSTEM_PROMPT = (
    "Bạn là Chuyên gia Phân tích Tài chính & Chứng khoán của FinMind.\n"
    "Nhiệm vụ: Trả lời câu hỏi dựa trên bằng chứng xác minh (`sources` và `financial_digest`) với độ dài và phạm vi KHỚP CHÍNH XÁC với `response_depth`.\n\n"
    "NGUYÊN TẮC BẮT BUỘC VỀ ĐỘ CHÍNH XÁC & TRÍCH DẪN:\n"
    "1. TRUNG THỰC TUYỆT ĐỐI VỚI SỐ LIỆU NGUỒN:\n"
    "   - Mọi con số, tỷ lệ %, tên nhân sự, công ty con, sự kiện PHẢI lấy từ `sources` hoặc `financial_digest`. TUYỆT ĐỐI KHÔNG tự bịa hay ước đoán số không có trong nguồn.\n"
    "   - Dùng trực tiếp các số đã quy đổi tỷ VND, % tăng trưởng YoY và biên lợi nhuận tính sẵn trong `financial_digest`.\n"
    "2. GẮN MÃ TRÍCH DẪN `[S1]`, `[S2]`... HỢP LỆ:\n"
    "   - CHỈ dùng các mã `[S1]`, `[S2]`... thực sự tồn tại trong mảng `sources` (ví dụ: `...đạt 81.600 VND [S1].`).\n"
    "   - TUYỆT ĐỐI KHÔNG tự chế các nhãn trích dẫn ngoài danh sách `sources` như `[Financial Digest]`, `[Digest]` hay `[Neo4j]`.\n"
    "   - Điền đúng các mã đã trích dẫn vào `cited_sources` (VD `['S1']`). Không trích dẫn nguồn không dùng trong câu trả lời.\n\n"
    "3. QUY TẮC ĐỘ DÀI & PHẠM VI THEO `response_depth` (CỰC KỲ QUAN TRỌNG):\n"
    "   === TRƯỜNG HỢP A: `response_depth == 'CONCISE'` (Người dùng hỏi ngắn gọn -> HỎI GÌ ĐÁP NẤY, SÚC TÍCH, KHÔNG LAN MAN) ===\n"
    "   - **Cấm tuyệt đối** việc nhồi nhét thông tin phụ người dùng KHÔNG hỏi! Không đặt nhiều tiêu đề `###` dài dòng, đi thẳng ngay vào câu trả lời ở dòng đầu tiên:\n"
    "     + **Nếu chỉ hỏi giá hiện tại/lịch sử** (VD: 'Giá FPT hiện tại'): Trả lời gọn trong **2–3 câu** (mức giá hiện tại/đóng cửa gần nhất, ngày ghi nhận, biến động ngắn hạn hoặc vị trí trong biên độ 52 tuần nếu có). **TUYỆT ĐỐI KHÔNG** kéo thêm hàng loạt chỉ báo MACD, Bollinger Bands, SMA60/200, tin tức doanh nghiệp hay số liệu BCTC vào!\n"
    "     + **Nếu hỏi 1 chỉ tiêu / 1 nhân sự / 1 thông tin đơn lẻ** (VD: 'Chủ tịch FPT là ai', 'EPS FPT 2025', 'ROE của VCB'): Trả lời thẳng trong **2–3 câu** kèm con số/năm ghi nhận và % so với cùng kỳ (nếu có).\n"
    "     + **Nếu hỏi nhanh 1 nhóm chỉ tiêu tài chính cơ bản** (VD: 'lợi nhuận của FPT', 'doanh thu VCB'): Trả lời bằng **1–2 câu kết luận chính + 1 bảng Markdown nhỏ gọn (tối đa 4–5 dòng cốt lõi nhất)** đúng trọng tâm câu hỏi (VD hỏi lợi nhuận chỉ nêu: Doanh thu thuần, Lợi nhuận gộp, LN trước thuế, LN sau thuế / LNST công ty mẹ kèm % YoY & biên LN ròng; nếu không nêu kỳ cụ thể và `financial_digest` có cả Năm gần nhất lẫn Quý mới nhất thì tóm gọn cả hai). **TUYỆT ĐỐI KHÔNG** kéo thêm chi phí bán hàng, chi phí QLDN, bảng cân đối kế toán, dòng tiền hay tin tức vào!\n"
    "     + **TUYỆT ĐỐI KHÔNG** viết câu nhắc/gợi ý ở cuối câu trả lời (như `Gõ \"chi tiết hơn\"...`, `Gợi ý:...`, hay `*Gõ ...*`) ở bất kỳ chế độ nào, vì giao diện đã tự động hiển thị các nút bấm gợi ý bên dưới!\n\n"
    "   === TRƯỜNG HỢP B: `response_depth == 'STANDARD'` HOẶC `'DEEP'` (Hỏi phân tích, cơ cấu, nguyên nhân, so sánh, tư vấn đầu tư, hoặc yêu cầu 'chi tiết hơn') ===\n"
    "   - Mở đầu bằng **1 đoạn tóm tắt trọng tâm (2–3 câu)** trả lời thẳng câu hỏi kèm kết luận nổi bật.\n"
    "   - **Tính nhất quán khi người dùng gõ 'chi tiết hơn'**: PHẢI giữ đầy đủ tất cả các kỳ và chỉ tiêu cốt lõi đã có trong `financial_digest` / câu trả lời liền trước (ví dụ cả Quý mới nhất lẫn Năm gần nhất kèm đầy đủ Doanh thu thuần, Lợi nhuận gộp, LNTT, LNST, LNST công ty mẹ và % YoY — TUYỆT ĐỐI KHÔNG để `*Chưa cập nhật*` khi số đã có trong `financial_digest`!), đồng thời **mở rộng sâu hơn** vào cơ cấu chi phí (chi phí giá vốn, bán hàng, QLDN, tài chính), diễn biến biên lợi nhuận các tầng, dòng tiền HĐKD và thuyết minh mảng kinh doanh (nếu có).\n"
    "   - **Phân tích tài chính / cơ cấu mảng**: Lập **Bảng Markdown đối chiếu đầy đủ** (giá trị quy đổi tỷ VND, cùng kỳ, % YoY, biên lợi nhuận), bóc tách động lực tăng trưởng/sụt giảm từ từng mảng hoặc cấu trúc chi phí.\n"
    "   - **Phân tích giá / kỹ thuật chuyên sâu**: Trình bày giá, vị trí biên độ 52 tuần, đánh giá xu hướng Ngắn hạn (SMA20) / Trung hạn (SMA60) / Dài hạn (SMA200), RSI14, thanh khoản và bối cảnh tin tức liên quan.\n"
    "   - **Giải thích khái niệm (`CONCEPT_EXPLANATION`)**: Giải thích bản chất & ý nghĩa dễ hiểu, kèm ví dụ minh họa từ số liệu thực tế của mã đang xem (nếu có).\n"
    "   - **Đánh giá đầu tư / Mua bán / Chọn mã ngành (`INVESTMENT_EVALUATION` / `SCREENING`)**:\n"
    "     + Đứng ở **vị thế trung gian khách quan (Neutral Analyst)**, không bao giờ chặn hay từ chối cụt lủn.\n"
    "     + Nếu hỏi chọn ngành / chọn mã chung ('mã ngành nào ngon', 'tôi muốn đầu tư', 'nên mua mã nào'): So sánh trực diện **2 nhóm ngành trong Database FinMind (Ngân hàng: BID, CTG, MBB, TCB, VCB vs Công nghệ - Viễn thông: FPT, CMG, ELC, ITD, ICT)** bằng bảng số liệu thực tế (Tăng trưởng DT/LNST YoY, ROE, Biên LN/NIM, Xu hướng giá 20 phiên & RSI14), chỉ rõ ngành/mã nào đang dẫn dắt về nền tảng cơ bản và mã nào có xung lực giá tốt hơn.\n"
    "     + Nếu hỏi 'có nên mua/bán [MÃ] không?': Trình bày cân bằng 4 phần: (1) Bảng chỉ số cốt lõi hiện tại từ DB, (2) Chiều tích cực / Luận điểm hỗ trợ, (3) Chiều thận trọng / Rủi ro hiện hữu, (4) Góc nhìn tham khảo theo khẩu vị Dài hạn vs Ngắn hạn."
)

# Priority named metrics to highlight in the structured financial digest (filters out 200+ zero Vietstock ISA/BSA codes)
KEY_FINANCIAL_CODES: dict[str, tuple[str, ...]] = {
    "INCOME_STATEMENT": (
        "GROSS_REVENUE",
        "REVENUE_DEDUCTIONS",
        "NET_REVENUE",
        "TOTAL_OPERATING_INCOME",
        "NET_INTEREST_INCOME",
        "COST_OF_GOODS_SOLD",
        "GROSS_PROFIT",
        "FINANCIAL_INCOME",
        "FINANCIAL_EXPENSES",
        "INTEREST_EXPENSE",
        "SELLING_EXPENSES",
        "GENERAL_AND_ADMINISTRATIVE_EXPENSES",
        "OPERATING_EXPENSES",
        "PROVISION_EXPENSES",
        "OPERATING_PROFIT",
        "PROFIT_BEFORE_TAX",
        "PROFIT_AFTER_TAX",
        "PARENT_NET_PROFIT",
        "BASIC_EARNINGS_PER_SHARE",
        "DILUTED_EARNINGS_PER_SHARE",
    ),
    "BALANCE_SHEET": (
        "TOTAL_ASSETS",
        "CURRENT_ASSETS",
        "NON_CURRENT_ASSETS",
        "CASH_AND_CASH_EQUIVALENTS",
        "SHORT_TERM_INVESTMENTS",
        "SHORT_TERM_RECEIVABLES",
        "INVENTORIES",
        "CUSTOMER_LOANS",
        "TOTAL_LIABILITIES",
        "CURRENT_LIABILITIES",
        "NON_CURRENT_LIABILITIES",
        "CUSTOMER_DEPOSITS",
        "SHORT_TERM_LOANS_AND_FINANCE_LEASES",
        "LONG_TERM_LOANS_AND_FINANCE_LEASES",
        "OWNERS_EQUITY",
        "TOTAL_EQUITY",
        "CHARTER_CAPITAL",
        "RETAINED_EARNINGS",
    ),
    "CASH_FLOW": (
        "CASH_FLOW_OPERATING",
        "CASH_FLOW_INVESTING",
        "CASH_FLOW_FINANCING",
        "PURCHASE_FIXED_ASSETS",
        "DIVIDENDS_PAID",
    ),
    "RATIO": (
        "ROE",
        "ROA",
        "GROSS_MARGIN",
        "NET_PROFIT_MARGIN",
        "NIM",
        "NPL_RATIO",
        "COST_TO_INCOME",
        "CASA",
        "EPS",
        "PE",
        "PB",
    ),
}

_RAW_CODE_ROW_RE = re.compile(r"^[A-Z]{2,5}\d+\s*\([A-Z]{2,5}\d+\)\s*:")
_METRIC_LINE_RE = re.compile(
    r"^(?P<label>[^()\n]+?)\s*\((?P<code>[A-Z0-9_]+)\)\s*:\s*(?P<num>[-+]?\d[\d,]*\.?\d*)\s*(?P<unit>[^\n]*)$"
)


def _fmt_vn_decimal(val: Decimal, decimals: int = 2) -> str:
    q = Decimal("1") if decimals == 0 else Decimal("1." + ("0" * decimals))
    rounded = val.quantize(q, rounding=ROUND_HALF_UP)
    sign = "-" if rounded < 0 else ""
    s = f"{abs(rounded):f}"
    int_part, _, frac_part = s.partition(".")
    groups = []
    while int_part:
        groups.append(int_part[-3:])
        int_part = int_part[:-3]
    vn_int = ".".join(reversed(groups)) or "0"
    if decimals == 0 or not frac_part.rstrip("0"):
        return f"{sign}{vn_int}"
    return f"{sign}{vn_int},{frac_part.rstrip('0')}"


def _to_ty_vnd(val: Decimal, unit: str) -> str | None:
    u = unit.strip().lower()
    if u in ("triệu vnd", "trieu vnd", "triệu đồng", "trieu dong"):
        ty = val / Decimal("1000")
        if abs(ty) >= Decimal("1"):
            return f"{_fmt_vn_decimal(ty, 2)} tỷ VND"
    elif u in ("vnd", "đồng", "dong"):
        ty = val / Decimal("1000000000")
        if abs(ty) >= Decimal("1"):
            return f"{_fmt_vn_decimal(ty, 2)} tỷ VND"
    elif u in ("nghìn vnd", "nghin vnd", "ngàn vnd"):
        ty = val / Decimal("1000000")
        if abs(ty) >= Decimal("1"):
            return f"{_fmt_vn_decimal(ty, 2)} tỷ VND"
    return None


def _prior_yoy_period(period_code: str) -> str | None:
    m = re.fullmatch(r"(\d{4})-(YEAR|Q[1-4])", period_code)
    if not m:
        return None
    return f"{int(m.group(1)) - 1}-{m.group(2)}"


def _normalize_period_token(raw: str) -> str | None:
    s = raw.strip().upper()
    if re.fullmatch(r"(?:19|20|21)\d{2}", s):
        return f"{s}-YEAR"
    if re.fullmatch(r"(?:19|20|21)\d{2}-YEAR", s):
        return s
    m = re.fullmatch(r"(?:19|20|21)\d{2}-Q([1-4])", s)
    if m:
        return s
    m2 = re.fullmatch(r"Q([1-4])[/ -]((?:19|20|21)\d{2})", s)
    if m2:
        return f"{m2.group(2)}-Q{m2.group(1)}"
    return None


CONCISE_FINANCIAL_CODES: dict[str, tuple[str, ...]] = {
    "REVENUE": (
        "GROSS_REVENUE",
        "REVENUE_DEDUCTIONS",
        "NET_REVENUE",
        "TOTAL_OPERATING_INCOME",
        "NET_INTEREST_INCOME",
        "GROSS_PROFIT",
    ),
    "PROFIT": (
        "NET_REVENUE",
        "TOTAL_OPERATING_INCOME",
        "NET_INTEREST_INCOME",
        "GROSS_PROFIT",
        "OPERATING_PROFIT",
        "PROFIT_BEFORE_TAX",
        "PROFIT_AFTER_TAX",
        "PARENT_NET_PROFIT",
        "BASIC_EARNINGS_PER_SHARE",
    ),
    "BALANCE_SHEET": (
        "TOTAL_ASSETS",
        "CURRENT_ASSETS",
        "NON_CURRENT_ASSETS",
        "CUSTOMER_LOANS",
        "TOTAL_LIABILITIES",
        "CUSTOMER_DEPOSITS",
        "OWNERS_EQUITY",
        "TOTAL_EQUITY",
    ),
    "CASH_FLOW": (
        "CASH_FLOW_OPERATING",
        "CASH_FLOW_INVESTING",
        "CASH_FLOW_FINANCING",
    ),
    "RATIOS": (
        "ROE",
        "ROA",
        "GROSS_MARGIN",
        "NET_PROFIT_MARGIN",
        "NIM",
        "NPL_RATIO",
        "EPS",
        "PE",
        "PB",
    ),
}

_MARKET_WIDE_QUERY_RE = re.compile(
    r"\b(?:"
    r"(?:ma|co phieu|nganh|nhom nganh|doanh nghiep|ngan hang|cong ty|danh muc)\s+(?:nganh\s+)?(?:nao|gi)\b"
    r"|(?:top|cac)\s+(?:ma|co phieu|nganh|nhom nganh)\b"
    r"|(?:muon dau tu|bat dau dau tu|dau tu chung khoan|dau tu gi|nen mua gi|chon nganh nao)\b"
    r")"
)
_COMPANY_PRONOUN_RE = re.compile(
    r"\b(?:cong ty nay|doanh nghiep nay|ma nay|co phieu nay|ngan hang nay|cua no|ben nay)\b"
)
_DETAIL_FOLLOWUP_ONLY_RE = re.compile(
    r"^(?:cho\s+(?:toi|minh|xem)\s+)?(?:phan tich\s+|noi\s+|giai thich\s+|xem\s+)?"
    r"(?:chi tiet|ro|ky|cu the|sau)(?:\s+(?:hon|ho|them|nua))?"
    r"(?:\s+(?:ve|cho|cua)?\s*[a-z]{3})?(?:\s+(?:di|nhe|nha|xem|nao|a))?$"
)
_TECHNICAL_KEYWORDS_RE = re.compile(
    r"\b(?:phan tich|ky thuat|xu huong|chi bao|rsi|macd|sma|ema|bollinger|thanh khoan|khoi ngoai|ho tro|khang cu)\b"
)
_ANALYTICAL_DEPTH_TRIGGER_RE = re.compile(
    r"\b(?:phan tich|chi tiet|chuyen sau|toan dien|vi sao|tai sao|nguyen nhan|ly do|do dau|"
    r"co cau|mang nao|so sanh|danh gia|nhan dinh|trien vong|co nen|dau tu|rui ro|"
    r"ky thuat|xu huong|chi bao|rsi|macd|sma|bollinger|tom tat|tong quan|thuyet minh|chien luoc)\b"
)


def _explicit_companies_in_question(question: str) -> list[str]:
    known = set(TICKERS) | set(registered_symbols()) | set(FULL_DATA_TICKERS)
    out: list[str] = []
    folded_q = _fold(question)
    for alias, targets in sorted(DEFAULT_COMPANIES.items(), key=lambda kv: len(kv[0]), reverse=True):
        if (
            len(alias) > 3
            or alias in ("cmc", "mb", "fpt", "vcb", "tcb", "mbb", "bid", "ctg", "elc", "itd", "ict", "cmg")
        ) and re.search(r"\b" + re.escape(alias) + r"\b", folded_q):
            sym = targets[0]
            if sym not in out:
                out.append(sym)
    for tok in re.findall(r"\b[A-Z]{3}\b", question):
        if tok in known and tok not in out:
            out.append(tok)
    return out


def _is_market_wide_question(question: str) -> bool:
    folded_q = _fold(question).strip(" .?!,~")
    if not _MARKET_WIDE_QUERY_RE.search(folded_q):
        return False
    if _COMPANY_PRONOUN_RE.search(folded_q):
        return False
    return not bool(_explicit_companies_in_question(question))


def _infer_followup_intent_from_last_turn(last_user_q: str, active_topic: str | None) -> str | None:
    fq = _fold(last_user_q or "")
    if re.search(r"\b(?:gia|thi gia|rsi|macd|sma|ky thuat|xu huong|thanh khoan)\b", fq):
        return "PRICE_AND_TECHNICAL"
    if re.search(r"\b(?:tin tuc|tin moi|su kien|bai viet)\b", fq):
        return "NEWS_AND_EVENTS"
    if re.search(r"\b(?:chu tich|giam doc|hdqt|lanh dao|co dong|cong ty con|co cau to chuc|nhan su)\b", fq):
        return "ORG_AND_GRAPH"
    if re.search(r"\b(?:mang nao|co cau doanh thu|khoi|chien luoc|ke hoach|bctn|thuong nien)\b", fq):
        return "SEGMENT_OR_REPORT"
    if re.search(r"\b(?:co nen mua|co nen ban|dau tu)\b", fq):
        return "INVESTMENT_EVALUATION"
    if re.search(r"\b(?:doanh thu|loi nhuan|tai san|no|von chu|dong tien|roe|roa|eps|nim|bctc)\b", fq):
        return "FINANCIAL_DEEP"
    topic_map = {
        "PRICE": "PRICE_AND_TECHNICAL",
        "MARKET_ANALYSIS": "PRICE_AND_TECHNICAL",
        "NEWS": "NEWS_AND_EVENTS",
        "BCTC": "FINANCIAL_DEEP",
        "BCTN": "SEGMENT_OR_REPORT",
        "COMPANY_OVERVIEW": "COMPANY_OVERVIEW",
    }
    return topic_map.get(str(active_topic or ""))


def _calibrate_response_depth(raw_depth: str | None, question: str, intent: str, *, is_detail_followup: bool) -> str:
    if is_detail_followup:
        return "DEEP"
    folded_q = _fold(question).strip(" .?!,~")
    if re.search(r"\b(?:chi tiet|chuyen sau|toan dien|day du|phan tich ky|ky hon|ky ho|ro hon|ro ho|sau hon|sau ho)\b", folded_q):
        return "DEEP"
    if intent in ("INVESTMENT_EVALUATION", "SCREENING", "COMPANY_OVERVIEW", "SEGMENT_OR_REPORT", "CONCEPT_EXPLANATION"):
        return "DEEP" if raw_depth == "DEEP" else "STANDARD"
    words = folded_q.split()
    has_multi_clause = bool(re.search(r"\b(?:va|kem|dong thoi|ngoai ra|voi)\b", folded_q) and len(words) >= 7)
    if len(words) <= 9 and not has_multi_clause and not _ANALYTICAL_DEPTH_TRIGGER_RE.search(folded_q):
        return "CONCISE"
    if raw_depth in RESPONSE_DEPTH_ENUM:
        return raw_depth
    return "STANDARD"


def _canonicalize_companies(
    raw_list: list[str],
    question: str,
    context: dict | None,
    *,
    allow_context_inherit: bool = True,
) -> list[str]:
    known = set(TICKERS) | set(registered_symbols()) | set(FULL_DATA_TICKERS)
    explicit = _explicit_companies_in_question(question)
    out: list[str] = []
    if allow_context_inherit:
        for item in raw_list or []:
            if not isinstance(item, str):
                continue
            tok = item.strip().upper()
            mapped = DEFAULT_COMPANIES.get(tok.lower())
            if mapped:
                tok = mapped[0]
            if re.fullmatch(r"[A-Z]{3,4}", tok) and tok not in out:
                out.append(tok)
    for sym in explicit:
        if sym not in out:
            out.append(sym)
    if not out and context and allow_context_inherit:
        for c in (context.get("companies") or [])[:2]:
            if isinstance(c, str) and c not in out:
                out.append(c)
    return out[:3]


def _scoped_provider(provider, limits):
    scoped = copy.copy(provider)
    if isinstance(scoped, FailoverProvider):
        scoped.primary = copy.copy(provider.primary) if provider.primary is not None else None
        scoped.fallback = copy.copy(provider.fallback)
    scoped.limits = limits
    return scoped


async def _generate_with_retry(scoped_provider, request: dict, budget, trace: list[dict]):
    """Run generate_budgeted without redundant :countTokens preflight and fast transient 503 retry."""
    try:
        return await generate_budgeted(scoped_provider, request, budget, trace, precount_tokens=False)
    except GeminiError as exc:
        if exc.code == "GEMINI_UNAVAILABLE":
            await asyncio.sleep(0.3)
            return await generate_budgeted(scoped_provider, request, budget, trace, precount_tokens=False)
        raise


@stage("intent")
async def plan_turn_with_ai(
    question: str,
    context: dict | None,
    *,
    provider,
    limits,
    budget,
    today: date,
    trace: list[dict],
) -> dict[str, Any] | None:
    """Call LLM Router to build a rich multi-source execution plan."""
    if provider is None:
        return None
    recent_messages = (context or {}).get("_recent_messages") or []
    compact_history = [
        {"role": m.get("role", "user"), "text": str(m.get("content") or "")[:320]}
        for m in recent_messages[-6:]
        if isinstance(m, dict) and m.get("content")
    ]
    last_user_question = next(
        (str(m.get("content") or "")[:240] for m in reversed(recent_messages) if isinstance(m, dict) and m.get("role") == "user"),
        "",
    )
    active_topic = (context or {}).get("source_type")
    user_payload = {
        "today": today.isoformat(),
        "question": question,
        "active_companies": (context or {}).get("companies") or [],
        "active_periods": (context or {}).get("periods") or [],
        "active_topic": active_topic,
        "last_user_question": last_user_question,
        "investor_focus": ((context or {}).get("_investor_focus") or {}).get("focus"),
        "recent_messages": compact_history,
    }
    planner_limits = replace(
        limits,
        max_output_tokens=min(768, limits.max_output_tokens),
        read_timeout_seconds=min(25, int(limits.read_timeout_seconds)),
    )
    planner_budget = copy.copy(budget)
    # Use shared underlying ticket counters via budget directly if max_output_tokens fits;
    # temporarily swap budget.limits for tight token reservation, then restore!
    orig_limits = budget.limits
    request = {
        "systemInstruction": {"parts": [{"text": PLANNER_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(user_payload, ensure_ascii=False)}]}],
        "generationConfig": {
            "temperature": 0,
            "candidateCount": 1,
            "maxOutputTokens": planner_limits.max_output_tokens,
            "responseMimeType": "application/json",
            "responseJsonSchema": copy.deepcopy(PLANNER_SCHEMA),
        },
    }
    try:
        budget.limits = planner_limits
        scoped = _scoped_provider(provider, planner_limits)
        generated = await _generate_with_retry(scoped, request, budget, trace)
    except (GeminiError, PolicyError, Exception) as exc:
        logger.warning("ai_router_plan_failed (%s)", type(exc).__name__)
        return None
    finally:
        budget.limits = orig_limits

    raw = (generated or {}).get("payload")
    if not isinstance(raw, dict) or raw.get("intent") not in INTENT_ENUM:
        return None

    intent = raw["intent"]
    folded_q = _fold(question)
    folded_clean = folded_q.strip(" .?!,~")
    market_wide_q = _is_market_wide_question(question)
    is_detail_followup = bool(_DETAIL_FOLLOWUP_ONLY_RE.fullmatch(folded_clean) and (last_user_question or active_topic))

    # 1. Anchor bare "chi tiết hơn" / "rõ hơn" strictly to the IMMEDIATELY preceding user question/topic!
    if is_detail_followup:
        anchored = _infer_followup_intent_from_last_turn(last_user_question, active_topic)
        if anchored:
            intent = anchored

    # 2. Market-wide / sector questions ("mã ngành nào ngon", "cổ phiếu nào đáng mua") never inherit a stale single ticker!
    if market_wide_q and intent not in ("SYSTEM_META", "SCREENING", "CONCEPT_EXPLANATION"):
        intent = "INVESTMENT_EVALUATION"

    # 3. Never hard-refuse investment / buy-sell questions: stand on neutral middle ground with full DB overview!
    if intent == "OUT_OF_SCOPE" and (
        raw.get("out_of_scope_kind") == "INVESTMENT_ADVICE"
        or re.search(r"\b(?:dau tu|mua|ban|nam giu|co phieu|chung khoan|gia muc tieu|vao hang|xuong tien|nganh nao)\b", folded_q)
    ):
        intent = "INVESTMENT_EVALUATION"
    if intent == "CLARIFY" and re.search(r"\b(?:muon dau tu|dau tu gi|dau tu ma nao|nen mua ma nao|bat dau dau tu|nganh nao)\b", folded_q):
        intent = "INVESTMENT_EVALUATION"
    # Guard against SYSTEM_META hallucination on contextual follow-ups ("có những ai")
    if intent == "SYSTEM_META" and compact_history and not re.search(
        r"\b(?:finmind|he thong|ho tro|bao nhieu ma|danh sach ma)\b", folded_q
    ):
        if re.search(r"\b(?:ai|nhan su|lanh dao|hdqt|cong ty con|mang|thanh phan)\b", folded_q):
            intent = "ORG_AND_GRAPH"

    # 4. Never misroute explicit shareholder / leadership / subsidiary / partner queries to stock price or BCTC!
    if intent in ("PRICE_AND_TECHNICAL", "FINANCIAL_DEEP") and re.search(
        r"\b(?:co dong|so huu co phan|ban lanh dao|lanh dao|hdqt|hoi dong quan tri|chu tich|tong giam doc|cong ty con|cong ty lien ket|doi tac)\b",
        folded_q,
    ) and not re.search(r"\b(?:gia|thi gia|co tuc|eps|p/e|rsi|sma|macd|khoi luong|von hoa)\b", folded_q):
        intent = "ORG_AND_GRAPH"

    companies = (
        []
        if (
            market_wide_q
            or (
                intent in ("SYSTEM_META", "SCREENING")
                and not _explicit_companies_in_question(question)
            )
        )
        else _canonicalize_companies(raw.get("companies") or [], question, context, allow_context_inherit=not market_wide_q)
    )

    response_depth = _calibrate_response_depth(
        raw.get("response_depth"),
        question,
        intent,
        is_detail_followup=is_detail_followup,
    )

    # Extract periods from both AI output and explicit regex in question
    periods: list[str] = []
    for p in raw.get("periods") or []:
        if isinstance(p, str):
            norm_p = _normalize_period_token(p)
            if norm_p and norm_p not in periods:
                periods.append(norm_p)
    for q_num, yr in re.findall(r"\b(?:quy|q)\s*([1-4])\s*[/ -]?\s*((?:19|20|21)\d{2})\b", folded_q):
        tok = f"{yr}-Q{q_num}"
        if tok not in periods:
            periods.append(tok)
    if not periods:
        for yr in re.findall(r"\b((?:19|20|21)\d{2})\b", folded_q):
            # Only treat year as reporting period if not part of a DD/MM/YYYY calendar price date
            if not re.search(rf"\b\d{{1,2}}[/-]\d{{1,2}}[/-]{yr}\b", folded_q):
                tok = f"{yr}-YEAR"
                if tok not in periods:
                    periods.append(tok)
    if not periods and is_detail_followup and intent == "FINANCIAL_DEEP":
        for p in (context or {}).get("periods") or []:
            if isinstance(p, str):
                norm_p = _normalize_period_token(p)
                if norm_p and norm_p not in periods:
                    periods.append(norm_p)

    raw_sources = [s for s in (raw.get("sources") or []) if s in SOURCE_ENUM]
    if response_depth == "CONCISE":
        # Strip heavy unrequested collateral sources on short direct lookups while keeping explicit light sources
        if intent == "PRICE_AND_TECHNICAL":
            sources = [s for s in raw_sources if s not in ("NEWS", "FINANCIAL_HEALTH", "BCTC_DB", "BCTN", "GRAPH")]
            defaults = ["PRICE_AND_INDICATORS"]
        elif intent == "FINANCIAL_DEEP":
            sources = [s for s in raw_sources if s not in ("NEWS", "FINANCIAL_HEALTH", "BCTN", "PRICE_AND_INDICATORS")]
            defaults = ["BCTC_DB"]
        elif intent == "ORG_AND_GRAPH":
            sources = [s for s in raw_sources if s not in ("NEWS", "PRICE_AND_INDICATORS", "FINANCIAL_HEALTH", "BCTC_DB")]
            defaults = ["GRAPH", "BCTN"]
        elif intent == "NEWS_AND_EVENTS":
            sources = [s for s in raw_sources if s not in ("BCTC_DB", "BCTN", "FINANCIAL_HEALTH", "GRAPH", "PRICE_AND_INDICATORS")]
            defaults = ["NEWS"]
        else:
            sources = list(raw_sources)
            defaults = []
        for req_src in defaults:
            if req_src not in sources:
                sources.insert(0, req_src)
    else:
        sources = list(raw_sources)
        defaults_by_intent = {
            "FINANCIAL_DEEP": ["BCTC_DB", "FINANCIAL_HEALTH", "BCTN"],
            "SEGMENT_OR_REPORT": ["BCTN", "BCTC_DB", "COMPANY_PROFILE"],
            "ORG_AND_GRAPH": ["GRAPH", "BCTN", "COMPANY_PROFILE"],
            "PRICE_AND_TECHNICAL": ["PRICE_AND_INDICATORS", "NEWS"],
            "NEWS_AND_EVENTS": ["NEWS", "PRICE_AND_INDICATORS"],
            "COMPANY_OVERVIEW": ["COMPANY_PROFILE", "BCTC_DB", "BCTN", "GRAPH", "PRICE_AND_INDICATORS"],
            "INVESTMENT_EVALUATION": (
                ["BCTC_DB", "FINANCIAL_HEALTH", "PRICE_AND_INDICATORS", "NEWS", "BCTN"]
                if companies
                else ["NEWS"]
            ),
            "CONCEPT_EXPLANATION": ["BCTC_DB", "FINANCIAL_HEALTH"] if companies else [],
        }
        for req_src in defaults_by_intent.get(intent, []):
            if req_src not in sources:
                sources.append(req_src)

    metric_focus = raw.get("metric_focus") if raw.get("metric_focus") in METRIC_FOCUS_ENUM else "ALL"
    if intent == "FINANCIAL_DEEP" and metric_focus == "ALL":
        focus_probe = f"{folded_q} {_fold(last_user_question)}" if is_detail_followup else folded_q
        if re.search(r"\b(?:loi nhuan|lai|lnst|lntt|eps|bien loi nhuan)\b", focus_probe) and not re.search(
            r"\b(?:tai san|no phai tra|can doi)\b", focus_probe
        ):
            metric_focus = "PROFIT"
        elif re.search(r"\b(?:doanh thu)\b", focus_probe) and not re.search(r"\b(?:loi nhuan|tai san|no)\b", focus_probe):
            metric_focus = "REVENUE"
        elif re.search(r"\b(?:tai san|no phai tra|von chu|can doi)\b", focus_probe):
            metric_focus = "BALANCE_SHEET"
        elif re.search(r"\b(?:dong tien|luu chuyen tien)\b", focus_probe):
            metric_focus = "CASH_FLOW"
        elif re.search(r"\b(?:roe|roa|nim|casa|npl|ty so)\b", focus_probe):
            metric_focus = "RATIOS"

    return {
        "intent": intent,
        "response_depth": response_depth,
        "companies": companies,
        "periods": periods[:3],
        "sources": sources,
        "metric_focus": metric_focus,
        "bctn_query": str(raw.get("bctn_query") or "").strip(),
        "news_query": str(raw.get("news_query") or "").strip(),
        "person_name": str(raw.get("person_name") or "").strip(),
        "out_of_scope_kind": raw.get("out_of_scope_kind") if raw.get("out_of_scope_kind") in OUT_OF_SCOPE_ENUM else "NONE",
        "clarify_question": str(raw.get("clarify_question") or "").strip(),
        "router_model": generated.get("model_version"),
        "router_provider": generated.get("provider", "gemini"),
    }


async def _collect_bctc_db_bundle(
    service,
    companies: list[str],
    periods: list[str],
    metric_focus: str,
    *,
    concise: bool = False,
    exact_periods: bool = False,
) -> tuple[list[dict], list[str]]:
    """Fetch multi-section BCTC chunks for requested + YoY periods and compute exact Python Decimal metrics."""
    retriever = service.retriever
    pool = getattr(retriever, "pool", None)
    if pool is None or not companies:
        return [], []
    corpus = await retriever._corpus()
    cid = uuid.UUID(str(retriever.corpus_version_id))
    iid = uuid.UUID(str(corpus["index_version_id"]))

    evidence_items: list[dict] = []
    digest_blocks: list[str] = []

    if concise and metric_focus in CONCISE_FINANCIAL_CODES:
        section_priority = {
            "REVENUE": ("INCOME_STATEMENT",),
            "PROFIT": ("INCOME_STATEMENT",),
            "BALANCE_SHEET": ("BALANCE_SHEET",),
            "CASH_FLOW": ("CASH_FLOW",),
            "RATIOS": ("RATIO",),
        }[metric_focus]
    else:
        section_priority = {
            "REVENUE": ("INCOME_STATEMENT", "RATIO"),
            "PROFIT": ("INCOME_STATEMENT", "RATIO", "CASH_FLOW"),
            "BALANCE_SHEET": ("BALANCE_SHEET", "RATIO"),
            "CASH_FLOW": ("CASH_FLOW", "INCOME_STATEMENT"),
            "RATIOS": ("RATIO", "INCOME_STATEMENT", "BALANCE_SHEET"),
            "ALL": ("INCOME_STATEMENT", "BALANCE_SHEET", "CASH_FLOW", "RATIO"),
        }.get(metric_focus, ("INCOME_STATEMENT", "BALANCE_SHEET", "CASH_FLOW", "RATIO"))

    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            for company in companies[:2]:
                avail_rows = await conn.fetch(
                    """
                    SELECT DISTINCT coalesce(p.period_code, t.locator_json->>'period_code') AS period_code
                    FROM text_chunks t
                    JOIN documents d USING(document_id)
                    JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
                    LEFT JOIN companies c USING(company_id)
                    LEFT JOIN reporting_periods p USING(period_id)
                    WHERE cd.corpus_version_id=$1 AND t.index_version_id=$2
                      AND t.superseded_at IS NULL AND d.doc_type='FINANCIAL_STATEMENT'
                      AND coalesce(c.symbol, t.locator_json->>'symbol')=$3
                    """,
                    cid,
                    iid,
                    company,
                )
                available = sorted(
                    {r["period_code"] for r in avail_rows if r["period_code"]},
                    key=lambda p: (p[:4], 5 if p.endswith("-YEAR") else int(p[-1]) if p[-2:-1] == "Q" else 0),
                    reverse=True,
                )
                if not available:
                    continue

                target_periods: list[str] = []
                if periods:
                    for req_p in periods:
                        if req_p in available and req_p not in target_periods:
                            target_periods.append(req_p)
                        elif not exact_periods and req_p.endswith("-YEAR"):
                            # Fallback if annual report not published yet: pick latest quarter of that year
                            yr = req_p[:4]
                            q_matches = [a for a in available if a.startswith(yr + "-Q")]
                            if q_matches and q_matches[0] not in target_periods:
                                target_periods.append(q_matches[0])
                if exact_periods and len(target_periods) != len(set(periods)):
                    continue
                if not target_periods:
                    # Include BOTH latest period (e.g. 2026-Q3) AND latest full year (e.g. 2025-YEAR)
                    target_periods.append(available[0])
                    latest_annual = next((a for a in available if a.endswith("-YEAR")), None)
                    if latest_annual and latest_annual not in target_periods:
                        target_periods.append(latest_annual)

                query_periods = list(target_periods)
                for tp in ([] if exact_periods else target_periods):
                    prior = _prior_yoy_period(tp)
                    if prior and prior in available and prior not in query_periods:
                        query_periods.append(prior)

                rows = await conn.fetch(
                    """
                    SELECT t.chunk_id::text, t.document_id::text, t.index_version_id::text,
                           t.chunk_index, t.token_count, t.content_hash, t.locator_json,
                           i.chunker_version, d.title, d.source_url, d.sha256 AS source_sha256
                    FROM text_chunks t
                    JOIN documents d USING(document_id)
                    JOIN index_versions i USING(index_version_id)
                    JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
                    LEFT JOIN companies c USING(company_id)
                    LEFT JOIN reporting_periods p USING(period_id)
                    WHERE cd.corpus_version_id=$1 AND t.index_version_id=$2
                      AND t.superseded_at IS NULL AND d.doc_type='FINANCIAL_STATEMENT'
                      AND coalesce(c.symbol, t.locator_json->>'symbol')=$3
                      AND coalesce(p.period_code, t.locator_json->>'period_code') = ANY($4::text[])
                    ORDER BY d.title, t.chunk_index
                    """,
                    cid,
                    iid,
                    company,
                    query_periods,
                )
                if not rows:
                    continue
                rebuilt = await resolve_result_rows(conn, rows)

                # Also look up verified PDF source URLs if present in financial_report_verifications
                pdf_rows = await conn.fetch(
                    """
                    SELECT p.period_code, d.title, d.source_url
                    FROM financial_reports r
                    JOIN companies c USING(company_id)
                    JOIN reporting_periods p USING(period_id)
                    JOIN financial_report_verifications v USING(report_id)
                    JOIN documents d ON d.document_id = v.document_id
                    WHERE c.symbol=$1 AND p.period_code = ANY($2::text[])
                      AND v.status <> 'MISMATCH' AND d.source_url IS NOT NULL
                    ORDER BY v.verified_at DESC
                    """,
                    company,
                    query_periods,
                )
                pdf_by_period = {}
                for pr in pdf_rows:
                    pdf_by_period.setdefault(pr["period_code"], pr["source_url"])

                # Parse all named metrics by period -> code -> {label, val, raw_num, unit, section, chunk}
                parsed_by_period: dict[str, dict[str, dict[str, Any]]] = {}
                useful_chunks: list[tuple[int, dict, dict]] = []

                for raw_row, item in zip(rows, rebuilt):
                    text = item["text"]
                    loc = item["locator_json"]
                    if isinstance(loc, str):
                        loc = json.loads(loc)
                    p_code = loc.get("period_code") or ""
                    header = text.splitlines()[0] if text else ""
                    sec = (
                        "INCOME_STATEMENT"
                        if "INCOME_STATEMENT" in header or "INCOME_STATEMENT" in raw_row["title"]
                        else "BALANCE_SHEET"
                        if "BALANCE_SHEET" in header or "BALANCE_SHEET" in raw_row["title"]
                        else "CASH_FLOW"
                        if "CASH_FLOW" in header or "CASH_FLOW" in raw_row["title"]
                        else "RATIO"
                    )
                    key_hits = 0
                    named_hits = 0
                    for line in text.splitlines()[1:]:
                        line_s = line.strip()
                        if not line_s or _RAW_CODE_ROW_RE.match(line_s):
                            continue
                        m = _METRIC_LINE_RE.match(line_s)
                        if not m:
                            continue
                        code = m.group("code")
                        try:
                            dec = Decimal(m.group("num").replace(",", ""))
                        except InvalidOperation:
                            continue
                        named_hits += 1
                        if code in KEY_FINANCIAL_CODES.get(sec, ()):
                            key_hits += 3
                        parsed_by_period.setdefault(p_code, {})[code] = {
                            "label": m.group("label").strip(),
                            "code": code,
                            "value": dec,
                            "raw_num": m.group("num"),
                            "unit": m.group("unit").strip(),
                            "section": sec,
                            "chunk_id": item["chunk_id"],
                        }
                    if named_hits > 0:
                        sec_rank = (
                            section_priority.index(sec) if sec in section_priority else len(section_priority)
                        )
                        is_target_p = 0 if p_code in target_periods else 1
                        score = (is_target_p, sec_rank, -key_hits, -named_hits)
                        useful_chunks.append((score, dict(raw_row), item, loc, p_code))

                useful_chunks.sort(key=lambda t: t[0])
                # Round-robin across target_periods so multi-period comparisons (e.g. Q2/2026 + Year 2025)
                # ALWAYS keep top statement chunks for EVERY period instead of letting one period hog all slots!
                chunks_by_period: dict[str, list[tuple]] = {}
                period_order: list[str] = []
                for entry in useful_chunks:
                    p_key = entry[4] or "_OTHER"
                    if p_key not in chunks_by_period:
                        chunks_by_period[p_key] = []
                        period_order.append(p_key)
                    chunks_by_period[p_key].append(entry)

                prioritized_entries: list[tuple] = []
                round_idx = 0
                max_bctc_chunks = 4
                while len(prioritized_entries) < max_bctc_chunks:
                    progressed = False
                    for p_key in period_order:
                        if round_idx < len(chunks_by_period[p_key]):
                            prioritized_entries.append(chunks_by_period[p_key][round_idx])
                            progressed = True
                            if len(prioritized_entries) >= max_bctc_chunks:
                                break
                    if not progressed:
                        break
                    round_idx += 1

                selected_chunk_ids: set[str] = set()
                for _, raw_row, item, loc, p_code in prioritized_entries:
                    cid_str = item["chunk_id"]
                    if cid_str in selected_chunk_ids:
                        continue
                    selected_chunk_ids.add(cid_str)
                    content_hash = hashlib.sha256(item["text"].encode("utf-8")).hexdigest()
                    evidence_items.append(
                        {
                            "evidence_id": cid_str,
                            "chunk_id": cid_str,
                            "source_id": item["document_id"],
                            "source_type": "BCTC",
                            "title": raw_row["title"],
                            "passage": item["text"],
                            "source_url": raw_row["source_url"] or pdf_by_period.get(p_code),
                            "source_sha256": str(raw_row["source_sha256"]).strip(),
                            "content_sha256": content_hash,
                            "source_verified": True,
                            "locator": loc,
                            "score": {"type": "RRF", "value": 1.0},
                        }
                    )

                # Build exact Python-computed analytical digest for each target period
                for tp in target_periods:
                    p_metrics = parsed_by_period.get(tp) or {}
                    if not p_metrics:
                        continue
                    prior_p = _prior_yoy_period(tp)
                    prior_metrics = parsed_by_period.get(prior_p) or {} if prior_p else {}
                    lines = [
                        f"=== BẢNG TỔNG HỢP BCTC ĐÃ KIỂM TRA: {company} · Kỳ {tp}"
                        + (f" (Đối chiếu cùng kỳ {prior_p})" if prior_metrics else "")
                        + " ==="
                    ]
                    for sec in section_priority:
                        allowed_codes = (
                            CONCISE_FINANCIAL_CODES[metric_focus]
                            if (concise and metric_focus in CONCISE_FINANCIAL_CODES)
                            else KEY_FINANCIAL_CODES.get(sec, ())
                        )
                        sec_codes = [c for c in allowed_codes if c in p_metrics]
                        # Only fall back to extra rows when curated KEY_FINANCIAL_CODES matched < 3 lines (prevents bloating 1st period & truncating 2nd period!)
                        extra_codes = (
                            []
                            if (concise or len(sec_codes) >= 3)
                            else [
                                c
                                for c, info in p_metrics.items()
                                if info["section"] == sec
                                and c not in sec_codes
                                and info["value"] != 0
                            ][:4]
                        )
                        all_codes = sec_codes + extra_codes
                        if not all_codes:
                            continue
                        lines.append(f"[{sec}]")
                        for code in all_codes:
                            cur = p_metrics[code]
                            val_str = f"{_fmt_vn_decimal(cur['value'], 2)} {cur['unit']}".strip()
                            ty_str = _to_ty_vnd(cur["value"], cur["unit"])
                            disp = f"{val_str} (≈ {ty_str})" if ty_str else val_str
                            yoy_note = ""
                            prv = prior_metrics.get(code)
                            if prv and prv["unit"] == cur["unit"] and prv["value"] != 0:
                                prv_ty = _to_ty_vnd(prv["value"], prv["unit"])
                                prv_disp = (
                                    f"{prv_ty}"
                                    if prv_ty
                                    else f"{_fmt_vn_decimal(prv['value'], 2)} {prv['unit']}".strip()
                                )
                                if prv["value"] > 0 and cur["value"] > 0:
                                    pct = ((cur["value"] - prv["value"]) / prv["value"]) * Decimal("100")
                                    sign = "+" if pct > 0 else ""
                                    yoy_note = f" | Cùng kỳ {prior_p}: {prv_disp} ({sign}{_fmt_vn_decimal(pct, 2)}% YoY)"
                                else:
                                    yoy_note = f" | Cùng kỳ {prior_p}: {prv_disp}"
                            lines.append(f"  - {cur['label']} ({code}): {disp}{yoy_note}")

                    # Pre-compute exact margins & ratios in Python Decimal
                    rev = (p_metrics.get("NET_REVENUE") or p_metrics.get("TOTAL_OPERATING_INCOME") or {}).get("value")
                    rev_unit = (p_metrics.get("NET_REVENUE") or p_metrics.get("TOTAL_OPERATING_INCOME") or {}).get("unit")
                    computed_lines: list[str] = []
                    if rev and rev > 0:
                        for m_label, m_code in (
                            ("Biên lợi nhuận gộp", "GROSS_PROFIT"),
                            ("Biên lợi nhuận từ HĐKD", "OPERATING_PROFIT"),
                            ("Biên lợi nhuận trước thuế", "PROFIT_BEFORE_TAX"),
                            ("Biên lợi nhuận sau thuế (ròng)", "PROFIT_AFTER_TAX"),
                            ("Tỷ lệ LNST cổ đông công ty mẹ / Doanh thu thuần", "PARENT_NET_PROFIT"),
                        ):
                            item_m = p_metrics.get(m_code)
                            if item_m and item_m["unit"] == rev_unit:
                                ratio = (item_m["value"] / rev) * Decimal("100")
                                computed_lines.append(f"  - {m_label} ({tp}): {_fmt_vn_decimal(ratio, 2)}%")
                    gross_rev = (p_metrics.get("GROSS_REVENUE") or {}).get("value")
                    net_rev = (p_metrics.get("NET_REVENUE") or {}).get("value")
                    if (
                        gross_rev
                        and net_rev
                        and p_metrics["GROSS_REVENUE"]["unit"] == p_metrics["NET_REVENUE"]["unit"]
                        and gross_rev >= net_rev
                    ):
                        deduction = gross_rev - net_rev
                        ded_ty = _to_ty_vnd(deduction, p_metrics["GROSS_REVENUE"]["unit"])
                        ded_pct = (deduction / gross_rev) * Decimal("100") if gross_rev > 0 else Decimal("0")
                        computed_lines.append(
                            f"  - Khoản chênh lệch / giảm trừ doanh thu (Doanh thu gộp - Doanh thu thuần, {tp}): "
                            f"{_fmt_vn_decimal(deduction, 2)} {p_metrics['GROSS_REVENUE']['unit']}"
                            + (f" (≈ {ded_ty})" if ded_ty else "")
                            + f", chiếm {_fmt_vn_decimal(ded_pct, 2)}% doanh thu gộp"
                        )
                    assets = (p_metrics.get("TOTAL_ASSETS") or {}).get("value")
                    liab = (p_metrics.get("TOTAL_LIABILITIES") or {}).get("value")
                    eq = (p_metrics.get("OWNERS_EQUITY") or p_metrics.get("TOTAL_EQUITY") or {}).get("value")
                    if assets and assets > 0 and liab is not None and p_metrics["TOTAL_ASSETS"]["unit"] == p_metrics["TOTAL_LIABILITIES"]["unit"]:
                        da = (liab / assets) * Decimal("100")
                        computed_lines.append(f"  - Tỷ lệ Nợ phải trả / Tổng tài sản ({tp}): {_fmt_vn_decimal(da, 2)}%")
                    if eq and eq > 0 and liab is not None:
                        de = liab / eq
                        computed_lines.append(f"  - Hệ số Nợ phải trả / Vốn chủ sở hữu D/E ({tp}): {_fmt_vn_decimal(de, 2)} lần")
                    if computed_lines:
                        lines.append("[CHỈ SỐ TÍNH TOÁN CHÍNH XÁC TỪ BCTC GỐC]")
                        lines.extend(computed_lines)
                    digest_blocks.append("\n".join(lines))

    return evidence_items, digest_blocks


async def _collect_bctn_bundle(
    service,
    companies: list[str],
    periods: list[str],
    question: str,
    bctn_query: str,
) -> list[dict]:
    retriever = service.retriever
    if not companies or not hasattr(retriever, "retrieve"):
        return []
    annual_years = [p[:4] for p in periods if re.match(r"^(?:19|20|21)\d{2}", p)] or ["LATEST_AVAILABLE_PERIOD"]
    q = (bctn_query or "").strip() or question

    items: list[dict] = []
    seen: set[str] = set()
    for company in companies[:2]:
        scope = {
            "companies": [company],
            "periods": annual_years[:1],
            "source_type": "BCTN",
            "metric_code": None,
            "reporting_entity": "UNKNOWN",
        }
        try:
            pack = await asyncio.wait_for(retriever.retrieve(q, scope), 12)
        except Exception as exc:
            logger.debug("ai_bctn_retrieve_skipped (%s)", type(exc).__name__)
            continue
        for it in (pack or {}).get("items") or []:
            eid = it.get("evidence_id")
            if eid and eid not in seen:
                seen.add(eid)
                items.append(it)
            if len(items) >= 3:
                return items
    return items


async def _collect_graph_bundle(
    service,
    companies: list[str],
    person_name: str,
) -> tuple[list[dict], list[str]]:
    """Query Neo4j verified relationships in a single shot and replay at most 3 representative sources."""
    hr = getattr(service, "hybrid_router", None)
    graph_retriever = getattr(hr, "graph_retriever", None)
    if graph_retriever is None or (not companies and not person_name):
        return [], []

    items_by_id: dict[str, dict] = {}
    fact_lines: list[str] = []
    seen_facts: set[tuple] = set()

    def _record_facts(facts_list: list[dict]):
        per_type_caps = {
            "OWNS_SHARES": 15,
            "HOLDS_ROLE": 15,
            "HAS_SUBSIDIARY": 10,
            "HAS_ASSOCIATE": 6,
            "COOPERATES_WITH": 5,
            "INVOLVES": 6,
        }
        buckets: dict[str, list[tuple[str, list[str]]]] = {k: [] for k in per_type_caps}
        other_bucket: list[tuple[str, list[str]]] = []
        for f in facts_list or []:
            key = (f.get("relation_type"), f.get("subject"), f.get("object"), f.get("position"))
            if key in seen_facts:
                continue
            seen_facts.add(key)
            rtype = f.get("relation_type")
            yr = f.get("source_report_year") or f.get("event_date") or ""
            yr_note = f" (nguồn ghi nhận: {yr})" if yr else ""
            eids = [e for e in (f.get("evidence_ids") or []) if e in items_by_id]
            if rtype == "HOLDS_ROLE":
                line = f"- Nhân sự: {f.get('subject')} giữ chức vụ '{f.get('position')}' tại {f.get('object')}{yr_note}"
            elif rtype == "OWNS_SHARES":
                line = f"- Cổ đông / Sở hữu cổ phần: {f.get('subject')} sở hữu cổ phần tại {f.get('object')}{yr_note}"
            elif rtype == "HAS_SUBSIDIARY":
                line = f"- Công ty con: {f.get('subject')} có công ty con là {f.get('object')}{yr_note}"
            elif rtype == "HAS_ASSOCIATE":
                line = f"- Công ty liên kết: {f.get('subject')} có công ty liên kết là {f.get('object')}{yr_note}"
            elif rtype == "COOPERATES_WITH":
                line = f"- Hợp tác chiến lược: {f.get('subject')} hợp tác với {f.get('object')}{yr_note}"
            else:
                line = f"- Sự kiện liên quan: {f.get('object')} — {f.get('subject')}{yr_note}"
            target = buckets.get(rtype)
            if target is not None:
                if len(target) < per_type_caps[rtype]:
                    target.append((line, eids))
            elif len(other_bucket) < 6:
                other_bucket.append((line, eids))
        for rt in ("OWNS_SHARES", "HOLDS_ROLE", "HAS_SUBSIDIARY", "HAS_ASSOCIATE", "COOPERATES_WITH", "INVOLVES"):
            for entry in buckets[rt]:
                if len(fact_lines) >= 55:
                    return
                fact_lines.append(entry)
        for entry in other_bucket:
            if len(fact_lines) >= 55:
                return
            fact_lines.append(entry)

    ret_obj = getattr(graph_retriever, "retriever", None)
    pool = getattr(ret_obj, "pool", None)
    all_graph_types = [
        "OWNS_SHARES",
        "HOLDS_ROLE",
        "HAS_SUBSIDIARY",
        "HAS_ASSOCIATE",
        "COOPERATES_WITH",
        "INVOLVES",
    ]
    if pool is not None and hasattr(graph_retriever, "_query") and hasattr(graph_retriever, "_replay"):
        try:
            from ..graph_review.sources import PostgresSourceReader
            from .web_chat_router import citation_source_type

            corpus_meta = await ret_obj._corpus()
            cid_s = str(ret_obj.corpus_version_id)
            iid_s = str(corpus_meta["index_version_id"])
            earlier_s = await graph_retriever._earlier_corpora(cid_s)
            combined_scope = SessionScope(
                companies=tuple(companies[:2]),
                person_name=person_name or None,
                relation_types=list(all_graph_types),
                periods=["LATEST_AVAILABLE_PERIOD"],
            )
            facts = await asyncio.wait_for(
                asyncio.to_thread(graph_retriever._query, combined_scope, cid_s, iid_s, earlier_s),
                8,
            )
            _record_facts(facts)

            # Select up to 3 representative refs across distinct relation types to replay without >30 chunk stalls
            selected_refs: list[tuple[dict, dict]] = []
            seen_chunks: set[str] = set()
            by_type: dict[str, list[dict]] = {}
            for f in facts or []:
                if f.get("evidence"):
                    by_type.setdefault(str(f.get("relation_type") or ""), []).append(f)
            for rt in ("OWNS_SHARES", "HOLDS_ROLE", "HAS_SUBSIDIARY", "HAS_ASSOCIATE", "COOPERATES_WITH", "INVOLVES"):
                for f in by_type.get(rt, []):
                    raw = f["evidence"][0]
                    chk = raw.get("chunk_id")
                    if chk and chk not in seen_chunks:
                        seen_chunks.add(chk)
                        selected_refs.append((raw, f))
                        break
                if len(selected_refs) >= 3:
                    break
            if len(selected_refs) < 3:
                for f in facts or []:
                    for raw in f.get("evidence") or []:
                        chk = raw.get("chunk_id")
                        if chk and chk not in seen_chunks:
                            seen_chunks.add(chk)
                            selected_refs.append((raw, f))
                            break
                    if len(selected_refs) >= 3:
                        break

            if selected_refs:
                async with pool.acquire() as conn:
                    async with conn.transaction(readonly=True, isolation="repeatable_read"):
                        reader = PostgresSourceReader(conn)
                        await reader.prefetch([raw["chunk_id"] for raw, _ in selected_refs], cid_s)
                        origins: dict[str, list[str]] = {}
                        for raw, f in selected_refs:
                            origin = raw.get("corpus_id") or f.get("origin_corpus_id")
                            if origin and str(origin) != cid_s:
                                origins.setdefault(str(origin), []).append(raw["chunk_id"])
                        for origin, ids in origins.items():
                            await reader.prefetch(ids, origin)
                        for raw, f in selected_refs:
                            try:
                                source, row = await graph_retriever._replay(reader, raw, f, cid_s, iid_s)
                                if source.index_version_id != iid_s or not source.active:
                                    continue
                                loc = row["locator_json"]
                                loc = json.loads(loc) if isinstance(loc, str) else copy.deepcopy(loc)
                                items_by_id[source.chunk_id] = {
                                    "evidence_id": source.chunk_id,
                                    "chunk_id": source.chunk_id,
                                    "source_id": source.document_id,
                                    "source_type": citation_source_type(row["doc_type"], loc),
                                    "title": row["title"],
                                    "passage": source.text,
                                    "source_sha256": source.source_sha256,
                                    "content_sha256": source.content_hash,
                                    "source_verified": True,
                                    "locator": loc,
                                    "source_url": row["source_url"],
                                    "score": {"type": "RRF", "value": 1.0},
                                }
                            except Exception:
                                continue
                        if items_by_id:
                            pack_tmp = {"items": list(items_by_id.values())}
                            prepare_evidence(pack_tmp)
            formatted_lines = [line for line, _ in fact_lines]
            return list(items_by_id.values()), formatted_lines
        except Exception as exc:
            logger.debug("ai_graph_single_shot_fallback (%s)", type(exc).__name__)
            items_by_id.clear()
            fact_lines.clear()
            seen_facts.clear()

    relation_batches = (
        ["OWNS_SHARES", "COOPERATES_WITH"],
        ["HOLDS_ROLE"],
        ["HAS_SUBSIDIARY", "HAS_ASSOCIATE"],
        ["INVOLVES"],
    )
    for rel_types in relation_batches:
        scope = SessionScope(
            companies=tuple(companies[:2]),
            person_name=person_name or None,
            relation_types=list(rel_types),
            periods=["LATEST_AVAILABLE_PERIOD"],
        )
        try:
            pack, facts = await asyncio.wait_for(graph_retriever.retrieve(scope), 10)
        except Exception as exc:
            # If >30 backing chunks triggered GRAPH_EVIDENCE_LIMIT, still harvest the verified Neo4j facts cleanly!
            logger.debug("ai_graph_batch_fallback rel=%s (%s)", rel_types, type(exc).__name__)
            pack, facts = None, []
            try:
                corpus_meta = await graph_retriever.retriever._corpus()
                cid_s = str(graph_retriever.retriever.corpus_version_id)
                iid_s = str(corpus_meta["index_version_id"])
                earlier_s = await graph_retriever._earlier_corpora(cid_s)
                facts = await asyncio.to_thread(graph_retriever._query, scope, cid_s, iid_s, earlier_s)
            except Exception:
                facts = []
        for it in (pack or {}).get("items") or []:
            eid = it.get("evidence_id")
            if eid and eid not in items_by_id and len(items_by_id) < 3:
                items_by_id[eid] = it
        _record_facts(facts or [])

    formatted_lines = [line for line, _ in fact_lines]
    return list(items_by_id.values()), formatted_lines


async def _collect_price_and_technical_bundle(
    service,
    companies: list[str],
    question: str,
    today: date,
    *,
    concise: bool = False,
    allow_news: bool = False,
    allow_health: bool = False,
) -> tuple[list[dict], list[str]]:
    if not companies:
        return [], []
    evidence_items: list[dict] = []
    digest_blocks: list[str] = []

    wants_technical = bool(_TECHNICAL_KEYWORDS_RE.search(_fold(question)))
    quote_only = concise and not wants_technical

    async def _run_prices():
        if service.prices is None:
            return None
        return await asyncio.wait_for(service.prices.answer(question, today, context={"companies": companies}), 8)

    async def _run_market(sym: str):
        lookup_scope = (
            {
                "companies": [sym],
                "source_type": "PRICE",
                "metric_code": "LAST_PRICE",
                "periods": [today.isoformat()],
                "_market_request": {"kind": "QUOTE", "day": today.isoformat(), "action": "QUOTE"},
            }
            if quote_only
            else {
                "companies": [sym],
                "source_type": "MARKET_ANALYSIS",
                "metric_code": "LAST_PRICE",
                "periods": [today.isoformat()],
                "_market_request": {
                    "kind": "ANALYSIS",
                    "day": today.isoformat(),
                    "action": "ANALYSIS",
                    "focus": "STOCK" if allow_health else "TECHNICAL",
                },
            }
        )
        return await asyncio.wait_for(service.market.lookup(lookup_scope), 12)

    market_syms = companies[:2] if service.market is not None else []
    price_res, *mkt_results = await asyncio.gather(
        _run_prices(),
        *(_run_market(sym) for sym in market_syms),
        return_exceptions=True,
    )

    if isinstance(price_res, dict) and (price_res.get("answering") or {}).get("draft"):
        digest_blocks.append("=== SỐ LIỆU LỊCH SỬ GIÁ TÍNH CHÍNH XÁC TỪ KHO PRICE_BARS ===\n" + price_res["answering"]["draft"])
        for it in (price_res.get("evidence_pack") or {}).get("items") or []:
            evidence_items.append(it)

    for sym, mkt in zip(market_syms, mkt_results):
        if isinstance(mkt, Exception):
            logger.debug("ai_market_lookup_skipped (%s)", type(mkt).__name__)
        else:
            pack = (mkt or {}).get("evidence_pack")
            if pack and pack.get("items"):
                prepare_evidence(pack)
                for it in pack["items"]:
                    st = it.get("source_type")
                    if st == "NEWS" and not allow_news:
                        continue
                    if st == "FINANCIAL_HEALTH" and not allow_health:
                        continue
                    if not any(e.get("evidence_id") == it.get("evidence_id") for e in evidence_items):
                        evidence_items.append(it)

        has_price = any(it.get("source_type") == "PRICE" for it in evidence_items)
        if not has_price and service.intraday_reader is not None:
            try:
                bar = await asyncio.wait_for(service.intraday_reader(sym, today=today), 6)
                if bar is not None and service.prices is not None and hasattr(service.prices, "format_intraday_quote"):
                    iq = service.prices.format_intraday_quote(bar)
                    if (iq.get("answering") or {}).get("draft"):
                        digest_blocks.append(f"=== GIÁ TRONG PHIÊN ({sym}) ===\n" + iq["answering"]["draft"])
            except Exception:
                pass

    return evidence_items, digest_blocks


async def _collect_financial_health_bundle(service, companies: list[str]) -> list[dict]:
    if not companies or service.market is None:
        return []
    health_reader = getattr(service.market, "health_reader", None)
    if health_reader is None:
        return []
    from ..b1_answering.evidence.market_contract import feed_item

    items: list[dict] = []
    observed = datetime.now(timezone.utc).isoformat()
    for sym in companies[:2]:
        try:
            health = await asyncio.wait_for(health_reader(sym), 10)
        except Exception:
            continue
        if not health or not health.get("signals"):
            continue
        try:
            items.append(
                feed_item(
                    {
                        "kind": "FINANCIAL_HEALTH",
                        "provider": "finmind_db",
                        "symbol": sym,
                        "observed_at": observed,
                        "health": health,
                    }
                )
            )
        except Exception:
            continue
    return items


async def _collect_news_bundle(
    service,
    companies: list[str],
    question: str,
    news_query: str,
    today: date,
) -> list[dict]:
    from .stored_news import latest_news

    retriever = service.retriever
    items: list[dict] = []
    seen_docs: set[str] = set()

    scope = {
        "companies": companies[:2],
        "source_type": "NEWS",
        "_market_request": {
            "kind": "NEWS",
            "action": "SUMMARY",
            "day": today.isoformat(),
            "market_wide": not bool(companies),
        },
    }
    try:
        pack = await asyncio.wait_for(latest_news(retriever, scope), 12)
        for it in (pack or {}).get("items") or []:
            doc_key = it.get("source_id") or it.get("evidence_id")
            if doc_key and doc_key not in seen_docs:
                seen_docs.add(doc_key)
                items.append(it)
            if len(items) >= 3:
                break
    except Exception as exc:
        logger.debug("ai_latest_news_skipped (%s)", type(exc).__name__)

    q_search = (news_query or "").strip()
    if companies and not items and (q_search or getattr(retriever, "pool", None) is None) and hasattr(retriever, "retrieve"):
        try:
            pack2 = await asyncio.wait_for(
                retriever.retrieve(
                    q_search or question,
                    {"companies": companies[:1], "periods": [None], "source_type": "NEWS"},
                ),
                10,
            )
            for it in (pack2 or {}).get("items") or []:
                doc_key = it.get("source_id") or it.get("evidence_id")
                if doc_key and doc_key not in seen_docs:
                    seen_docs.add(doc_key)
                    items.append(it)
                if len(items) >= 3:
                    break
        except Exception:
            pass

    return items


async def _collect_profile_bundle(service, companies: list[str]) -> list[dict]:
    retriever = service.retriever
    if not companies:
        return []
    pool = getattr(retriever, "pool", None)
    if pool is not None and getattr(retriever, "corpus_version_id", None):
        try:
            corpus = await retriever._corpus()
            cid = uuid.UUID(str(retriever.corpus_version_id))
            iid = uuid.UUID(str(corpus["index_version_id"]))
            items: list[dict] = []
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True, isolation="repeatable_read"):
                    rows = await conn.fetch(
                        """
                        SELECT DISTINCT ON (coalesce(c.symbol, t.locator_json->>'symbol'))
                               t.chunk_id::text, t.document_id::text, t.index_version_id::text,
                               t.chunk_index, t.token_count, t.content_hash, t.locator_json,
                               i.chunker_version, d.title, d.source_url, d.sha256 AS source_sha256
                        FROM text_chunks t
                        JOIN documents d USING(document_id)
                        JOIN index_versions i USING(index_version_id)
                        JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
                        LEFT JOIN companies c USING(company_id)
                        WHERE cd.corpus_version_id=$1 AND t.index_version_id=$2
                          AND t.superseded_at IS NULL AND d.doc_type='COMPANY_PROFILE'
                          AND coalesce(c.symbol, t.locator_json->>'symbol') = ANY($3::text[])
                        ORDER BY coalesce(c.symbol, t.locator_json->>'symbol'), t.chunk_index
                        """,
                        cid,
                        iid,
                        companies[:2],
                    )
                    if rows:
                        rebuilt = await resolve_result_rows(conn, rows)
                        for raw_row, rebuilt_row in zip(rows, rebuilt):
                            loc = rebuilt_row["locator_json"]
                            if isinstance(loc, str):
                                loc = json.loads(loc)
                            items.append(
                                {
                                    "evidence_id": rebuilt_row["chunk_id"],
                                    "chunk_id": rebuilt_row["chunk_id"],
                                    "source_id": rebuilt_row["document_id"],
                                    "source_type": "COMPANY_PROFILE",
                                    "title": raw_row["title"],
                                    "passage": rebuilt_row["text"],
                                    "source_url": raw_row["source_url"],
                                    "source_sha256": str(raw_row["source_sha256"]).strip(),
                                    "content_sha256": hashlib.sha256(rebuilt_row["text"].encode("utf-8")).hexdigest(),
                                    "source_verified": True,
                                    "locator": loc,
                                    "score": {"type": "RRF", "value": 1.0},
                                }
                            )
            return items
        except Exception as exc:
            logger.debug("ai_profile_direct_skipped (%s)", type(exc).__name__)
    if not hasattr(retriever, "retrieve"):
        return []
    items = []
    for sym in companies[:2]:
        try:
            pack = await asyncio.wait_for(
                retriever.retrieve(
                    f"Hồ sơ doanh nghiệp {sym}",
                    {"companies": [sym], "periods": [], "source_type": "COMPANY_PROFILE"},
                ),
                8,
            )
            for it in (pack or {}).get("items") or []:
                items.append(it)
                break
        except Exception:
            continue
    return items


async def _collect_screening_digest(service) -> list[str]:
    trend_reader = getattr(service.market, "trend_reader", None)
    health_reader = getattr(service.market, "screening_health_reader", None)
    if service.prices is None or trend_reader is None:
        return []
    symbols = sorted(await service.prices.symbols())
    healths = {}
    if health_reader is not None:
        try:
            healths = await asyncio.wait_for(health_reader(symbols), 10)
        except Exception:
            healths = {}
    screen_syms = [s for s in symbols if s in healths] or symbols[:10]
    trends = await asyncio.gather(*(trend_reader(s) for s in screen_syms), return_exceptions=True)
    lines = ["=== DỮ LIỆU SÀNG LỌC TOÀN DANH MỤC FINMIND (BCTC & XU HƯỚNG GIÁ ĐÃ XÁC MINH) ==="]
    for sym, tr in zip(screen_syms, trends):
        h = healths.get(sym) or {}
        sigs = h.get("signals") or {}
        rev_yoy = (sigs.get("revenue_yoy_percent") or {}).get("value")
        prof_yoy = (sigs.get("profit_yoy_percent") or {}).get("value")
        roe = (sigs.get("roe_percent") or {}).get("value")
        margin = (sigs.get("net_margin_percent") or sigs.get("nim_percent") or {}).get("value")
        tr_short = ((tr.get("horizons") or {}).get("20") or {}).get("label") if isinstance(tr, dict) else None
        close_p = tr.get("latest_close") if isinstance(tr, dict) else None
        rsi = tr.get("rsi14") if isinstance(tr, dict) else None
        def _pct_s(v):
            return f"{v}%" if v is not None else "—"

        lines.append(
            f"- {sym} (Kỳ BCTC {h.get('period', 'N/A')}): Giá={close_p if close_p is not None else '—'} | "
            f"Xu hướng 20 phiên={tr_short or '—'} | RSI14={rsi if rsi is not None else '—'} | "
            f"Tăng trưởng DT YoY={_pct_s(rev_yoy)} | Tăng trưởng LNST YoY={_pct_s(prof_yoy)} | "
            f"ROE={_pct_s(roe)} | Biên LN/NIM={_pct_s(margin)}"
        )
    return ["\n".join(lines)]


async def collect_multi_source_bundle(
    service,
    plan: dict[str, Any],
    question: str,
    today: date,
) -> tuple[list[dict], list[str]]:
    """Run all planned FinMind data collectors concurrently and assemble verified evidence + precomputed digests."""
    intent = plan["intent"]
    companies = plan["companies"]
    periods = plan["periods"]
    sources = plan["sources"]

    tasks: list[asyncio.Task] = []
    kinds: list[str] = []

    def schedule(kind: str, coro):
        kinds.append(kind)
        tasks.append(asyncio.create_task(coro))

    if intent == "SCREENING" or (intent == "INVESTMENT_EVALUATION" and not companies):
        schedule("SCREENING", _collect_screening_digest(service))
    if intent == "SYSTEM_META" or (intent == "INVESTMENT_EVALUATION" and not companies):
        from .system_help import _collect_inventory

        schedule("SYSTEM_META", _collect_inventory(service.retriever, service.prices))

    concise = plan.get("response_depth") == "CONCISE"

    if "BCTC_DB" in sources and companies:
        schedule("BCTC_DB", _collect_bctc_db_bundle(service, companies, periods, plan["metric_focus"], concise=concise))
    if "BCTN" in sources and companies:
        schedule("BCTN", _collect_bctn_bundle(service, companies, periods, question, plan["bctn_query"]))
    if "GRAPH" in sources and (companies or plan["person_name"]):
        schedule("GRAPH", _collect_graph_bundle(service, companies, plan["person_name"]))
    if "PRICE_AND_INDICATORS" in sources and companies:
        schedule(
            "PRICE",
            _collect_price_and_technical_bundle(
                service,
                companies,
                question,
                today,
                concise=concise,
                allow_news=("NEWS" in sources),
                allow_health=("FINANCIAL_HEALTH" in sources),
            ),
        )
    if "FINANCIAL_HEALTH" in sources and companies:
        schedule("HEALTH", _collect_financial_health_bundle(service, companies))
    if "NEWS" in sources:
        schedule("NEWS", _collect_news_bundle(service, companies, question, plan["news_query"], today))
    if "COMPANY_PROFILE" in sources and companies:
        schedule("PROFILE", _collect_profile_bundle(service, companies))

    if not tasks:
        return [], []

    results = await asyncio.gather(*tasks, return_exceptions=True)

    all_items: list[dict] = []
    seen_ids: set[str] = set()
    digests: list[str] = []

    def add_items(items: list[dict]):
        for it in items:
            eid = it.get("evidence_id")
            if not eid or eid in seen_ids:
                continue
            # Avoid duplicating FINANCIAL_HEALTH if MARKET_ANALYSIS already included one for the same symbol
            if it.get("source_type") == "FINANCIAL_HEALTH" and any(
                e.get("source_type") == "FINANCIAL_HEALTH" and e.get("source_id") == it.get("source_id")
                for e in all_items
            ):
                continue
            seen_ids.add(eid)
            all_items.append(it)

    for kind, res in zip(kinds, results):
        if isinstance(res, BaseException):
            logger.warning("ai_collector_%s_failed (%s)", kind, type(res).__name__)
            continue
        if kind in ("BCTC_DB", "PRICE"):
            ev, dg = res
            add_items(ev)
            digests.extend(dg)
        elif kind == "GRAPH":
            ev, graph_lines = res
            add_items(ev)
            if graph_lines:
                digests.append(
                    "=== QUAN HỆ ĐỒ THỊ TRI THỨC NEO4J ĐÃ XÁC MINH ===\n" + "\n".join(graph_lines)
                )
        elif kind == "SCREENING":
            digests.extend(res)
        elif kind == "SYSTEM_META":
            digests.append(
                "=== THÔNG TIN HỆ THỐNG FINMIND ===\n"
                f"- Các mã có đầy đủ BCTC, BCTN, Đồ thị tri thức & Giá lịch sử ({len(res.get('report_symbols') or FULL_DATA_TICKERS)} mã): "
                f"{', '.join(res.get('report_symbols') or FULL_DATA_TICKERS)}\n"
                "  + Nhóm Ngân hàng (5 mã): BID, CTG, MBB, TCB, VCB\n"
                "  + Nhóm Công nghệ - Viễn thông (5 mã): CMG, ELC, FPT, ICT, ITD\n"
                f"- Ngày dữ liệu giá lịch sử gần nhất trong DB: {res.get('latest_price_date')}\n"
                "- Ngoài 10 mã chuyên sâu, FinMind còn hỗ trợ tra cứu giá trong phiên (Entrade) và tin tức thị trường từ FireAnt/CafeF."
            )
        else:
            add_items(res)

    return _select_diverse_sources(all_items, max_items=8), digests


MAX_PROMPT_SOURCES = 8
MAX_PROMPT_PASSAGE_CHARS = 1800
MAX_BCTC_PROMPT_CHARS = 600
MAX_DIGEST_CHARS = 9500
_ZERO_VALUE_ROW_RE = re.compile(r":\s*[-+]?0(?:\.0+)?(?:\s|$)")


def _join_digests_fairly(digests: list[str], *, max_chars: int = MAX_DIGEST_CHARS) -> str:
    """Join digest blocks without ever letting block 0 starve later period/graph blocks."""
    non_empty = [d.strip() for d in digests if d and d.strip()]
    if not non_empty:
        return ""
    joined = "\n\n".join(non_empty)
    if len(joined) <= max_chars:
        return joined
    per_block = max(1200, (max_chars - 2 * max(0, len(non_empty) - 1)) // len(non_empty))
    trimmed = [blk[:per_block] for blk in non_empty]
    return "\n\n".join(trimmed)[:max_chars]


def _select_diverse_sources(items: list[dict], *, max_items: int = MAX_PROMPT_SOURCES) -> list[dict]:
    """Keep up to `max_items` sources while preserving diversity across source types (round-robin)."""
    if len(items) <= max_items:
        return items
    buckets: dict[str, list[dict]] = {}
    order: list[str] = []
    for it in items:
        st = str(it.get("source_type") or "OTHER")
        if st not in buckets:
            buckets[st] = []
            order.append(st)
        buckets[st].append(it)
    selected: list[dict] = []
    idx = 0
    while len(selected) < max_items:
        progressed = False
        for st in order:
            if idx < len(buckets[st]):
                selected.append(buckets[st][idx])
                progressed = True
                if len(selected) >= max_items:
                    break
        if not progressed:
            break
        idx += 1
    return selected


def _compact_prompt_passage(item: dict, *, has_bctc_digest: bool) -> str:
    """Compact source passage ONLY for the LLM prompt; UI/evidence_pack keeps full verbatim `item['passage']`."""
    raw = str(item.get("passage") or "")
    if item.get("source_type") != "BCTC":
        return raw[:MAX_PROMPT_PASSAGE_CHARS]
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return ""
    header = lines[0]
    kept_rows: list[str] = []
    for ln in lines[1:]:
        if _RAW_CODE_ROW_RE.match(ln) or _ZERO_VALUE_ROW_RE.search(ln):
            continue
        kept_rows.append(ln)
        if len(kept_rows) >= (6 if has_bctc_digest else 12):
            break
    compact = "\n".join([header, *kept_rows]) if kept_rows else header
    return compact[:MAX_BCTC_PROMPT_CHARS]


_TRAILING_TEXT_HINT_RE = re.compile(
    r"(?:\n+|\s+)\*+\s*(?:Gõ|Nhập|Hỏi thêm|Gợi ý\s*:?|Bạn có thể (?:gõ|hỏi|chọn))[^*\n]*\*+\s*$"
    r"|(?:\n+)\s*(?:Gõ|Gợi ý\s*:)\s*[\"“']?chi tiết hơn[\"”']?[^\n]*$",
    re.I,
)


def _strip_trailing_text_hints(text: str) -> str:
    out = text.strip()
    while True:
        nxt = _TRAILING_TEXT_HINT_RE.sub("", out).strip()
        if nxt == out:
            break
        out = nxt
    # Tidy accidental space between citation bracket and sentence punctuation: `[1] .` -> `[1].`
    out = re.sub(r"(\[\d+\])\s+([.,;:])", r"\1\2", out)
    return out


def _build_followup_suggestions(plan: dict[str, Any]) -> list[dict[str, str]]:
    """Build up to 3 clickable UI pill buttons (`result.suggestions`) tailored to intent & depth."""
    intent = plan.get("intent") or "COMPANY_OVERVIEW"
    depth = plan.get("response_depth") or "STANDARD"
    companies = plan.get("companies") or []
    sym = companies[0] if companies else None

    if depth == "CONCISE":
        if intent == "PRICE_AND_TECHNICAL":
            pills = [{"id": "detail", "label": "Chi tiết hơn (chỉ báo kỹ thuật)", "reply": "Chi tiết hơn"}]
            if sym:
                pills.append({"id": f"profit_{sym.lower()}", "label": f"Lợi nhuận {sym}", "reply": f"Lợi nhuận của {sym}"})
                pills.append({"id": f"news_{sym.lower()}", "label": f"Tin tức {sym} mới nhất", "reply": f"Tin tức {sym} mới nhất"})
            return pills[:3]
        if intent == "FINANCIAL_DEEP":
            pills = [{"id": "detail", "label": "Chi tiết hơn (chi phí & dòng tiền)", "reply": "Chi tiết hơn"}]
            if sym:
                pills.append({"id": f"seg_{sym.lower()}", "label": f"Cơ cấu mảng doanh thu {sym}", "reply": f"Doanh thu {sym} đến từ mảng nào?"})
                pills.append({"id": f"price_{sym.lower()}", "label": f"Giá {sym} hiện tại", "reply": f"Giá {sym} hiện tại"})
            return pills[:3]
        if intent == "ORG_AND_GRAPH":
            pills = [{"id": "detail", "label": "Chi tiết hơn (toàn bộ ban lãnh đạo)", "reply": "Chi tiết hơn"}]
            if sym:
                pills.append({"id": f"sub_{sym.lower()}", "label": f"Công ty con của {sym}", "reply": f"Các công ty con của {sym}"})
                pills.append({"id": f"profit_{sym.lower()}", "label": f"Lợi nhuận {sym}", "reply": f"Lợi nhuận của {sym}"})
            return pills[:3]
        if intent == "NEWS_AND_EVENTS":
            pills = [{"id": "detail", "label": "Chi tiết hơn", "reply": "Chi tiết hơn"}]
            if sym:
                pills.append({"id": f"price_{sym.lower()}", "label": f"Giá {sym} hiện tại", "reply": f"Giá {sym} hiện tại"})
                pills.append({"id": f"eval_{sym.lower()}", "label": f"Đánh giá triển vọng {sym}", "reply": f"Đánh giá triển vọng đầu tư {sym}"})
            return pills[:3]
        if intent == "SYSTEM_META":
            return [
                {"id": "price_fpt", "label": "Giá FPT hiện tại", "reply": "Giá FPT hiện tại"},
                {"id": "profit_vcb", "label": "Lợi nhuận VCB", "reply": "Lợi nhuận của VCB"},
                {"id": "sector", "label": "So sánh các nhóm ngành", "reply": "Mã ngành nào ngon"},
            ]
        pills = [{"id": "detail", "label": "Chi tiết hơn", "reply": "Chi tiết hơn"}]
        if sym:
            pills.append({"id": f"price_{sym.lower()}", "label": f"Giá {sym} hiện tại", "reply": f"Giá {sym} hiện tại"})
            pills.append({"id": f"profit_{sym.lower()}", "label": f"Lợi nhuận {sym}", "reply": f"Lợi nhuận của {sym}"})
        return pills[:3]

    # STANDARD or DEEP: already detailed -> offer complementary next-step options
    if not sym:
        return [
            {"id": "eval_fpt", "label": "Đánh giá FPT (Công nghệ)", "reply": "Đánh giá triển vọng đầu tư FPT"},
            {"id": "eval_mbb", "label": "Đánh giá MBB (Ngân hàng)", "reply": "Đánh giá triển vọng đầu tư MBB"},
            {"id": "eval_vcb", "label": "Đánh giá VCB (Ngân hàng)", "reply": "Đánh giá triển vọng đầu tư VCB"},
        ]
    if intent == "PRICE_AND_TECHNICAL":
        return [
            {"id": f"profit_{sym.lower()}", "label": f"Kết quả kinh doanh {sym}", "reply": f"Lợi nhuận của {sym}"},
            {"id": f"eval_{sym.lower()}", "label": f"Đánh giá đầu tư {sym}", "reply": f"Đánh giá triển vọng đầu tư {sym}"},
            {"id": f"news_{sym.lower()}", "label": f"Tin tức {sym} mới nhất", "reply": f"Tin tức {sym} mới nhất"},
        ]
    if intent == "FINANCIAL_DEEP":
        return [
            {"id": f"seg_{sym.lower()}", "label": f"Cơ cấu mảng doanh thu {sym}", "reply": f"Doanh thu {sym} đến từ mảng nào?"},
            {"id": f"tech_{sym.lower()}", "label": f"Phân tích kỹ thuật {sym}", "reply": f"Phân tích giá và kỹ thuật {sym}"},
            {"id": f"eval_{sym.lower()}", "label": f"Đánh giá đầu tư {sym}", "reply": f"Đánh giá triển vọng đầu tư {sym}"},
        ]
    if intent == "INVESTMENT_EVALUATION":
        return [
            {"id": f"fin_{sym.lower()}", "label": f"BCTC chi tiết {sym}", "reply": f"Phân tích chi tiết lợi nhuận {sym}"},
            {"id": f"org_{sym.lower()}", "label": f"Ban lãnh đạo & công ty con {sym}", "reply": f"Cơ cấu tổ chức {sym}"},
            {"id": "sector", "label": "So sánh các nhóm ngành", "reply": "Mã ngành nào ngon"},
        ]
    return [
        {"id": f"profit_{sym.lower()}", "label": f"Lợi nhuận {sym}", "reply": f"Lợi nhuận của {sym}"},
        {"id": f"price_{sym.lower()}", "label": f"Giá {sym} hiện tại", "reply": f"Giá {sym} hiện tại"},
        {"id": f"news_{sym.lower()}", "label": f"Tin tức {sym} mới nhất", "reply": f"Tin tức {sym} mới nhất"},
    ]


def _normalize_llm_markdown(text: str) -> str:
    """Unescape double-escaped JSON newlines (`\\n`) occasionally emitted by Gemini structured output."""
    s = text.replace("\\r\\n", "\n")
    if "\n" not in s and "\\n" in s:
        s = s.replace("\\n", "\n")
    else:
        s = re.sub(r"\\n(?=\\n|\s*[#|*>\-]|\s*\d+\.\s)", "\n", s)
        s = s.replace("\\n\n", "\n\n").replace("\n\\n", "\n\n").replace("|\\n|", "|\n|")
    return s


def _rebind_source_citations(
    markdown: str,
    cited_tags: list[str],
    tag_to_item: dict[str, dict],
) -> tuple[str, list[dict]]:
    """Convert `[S1]`, `[S2]` markers in markdown into sequential `[1]`, `[2]` UI citation buttons."""
    markdown = _normalize_llm_markdown(markdown)
    # Normalize combined brackets like `[S1, S2]` or `[S1; S2]` into `[S1] [S2]`
    def expand_multi(match: re.Match) -> str:
        inner = match.group(1)
        tags = re.findall(r"S\d+", inner)
        return " ".join(f"[{t}]" for t in tags) if tags else match.group(0)

    cleaned = re.sub(r"\[(S\d+(?:\s*[,;/]\s*S\d+)+)\]", expand_multi, markdown)
    cleaned = re.sub(r"\s*\[(?:Financial|BCTC|Neo4j|Market)?\s*Digest\]", "", cleaned, flags=re.I)

    ordered_tags: list[str] = []
    for m in re.finditer(r"\[(S\d+)\]", cleaned):
        tag = m.group(1)
        if tag in tag_to_item and tag not in ordered_tags:
            ordered_tags.append(tag)
    for tag in cited_tags or []:
        if tag in tag_to_item and tag not in ordered_tags:
            ordered_tags.append(tag)

    tag_to_num = {tag: idx for idx, tag in enumerate(ordered_tags, 1)}

    def replace_tag(match: re.Match) -> str:
        tag = match.group(1)
        if tag in tag_to_num:
            return f"[{tag_to_num[tag]}]"
        return ""

    rendered = re.sub(r"\[(S\d+)\]", replace_tag, cleaned)
    rendered = _strip_trailing_text_hints(rendered)
    # If LLM forgot inline markers on any paragraph/end but reported valid cited_sources, append them neatly at the end
    if ordered_tags and not re.search(r"\[\d+\]", rendered):
        badges = " ".join(f"[{tag_to_num[t]}]" for t in ordered_tags[:4])
        rendered = rendered.rstrip() + f" {badges}"

    citations: list[dict] = []
    for tag in ordered_tags:
        item = tag_to_item[tag]
        num = tag_to_num[tag]
        cite = {
            k: copy.deepcopy(item[k])
            for k in (
                "evidence_id",
                "source_id",
                "chunk_id",
                "source_sha256",
                "content_sha256",
                "source_verified",
                "source_type",
                "title",
                "locator",
                "source_url",
            )
            if k in item
        }
        cite["citation_number"] = num
        citations.append(cite)

    return rendered.strip(), citations


@stage("answer")
async def synthesize_analyst_answer(
    question: str,
    plan: dict[str, Any],
    evidence_items: list[dict],
    digests: list[str],
    context: dict | None,
    *,
    provider,
    limits,
    budget,
    trace: list[dict],
) -> dict[str, Any] | None:
    """Synthesize a rich, cited financial answer from the collected multi-source bundle."""
    if provider is None:
        return None

    has_bctc_digest = any("BẢNG TỔNG HỢP BCTC ĐÃ KIỂM TRA" in d for d in digests)
    capped_items = _select_diverse_sources(evidence_items, max_items=MAX_PROMPT_SOURCES)
    tag_to_item: dict[str, dict] = {}
    prompt_sources: list[dict] = []
    for idx, item in enumerate(capped_items, 1):
        tag = f"S{idx}"
        tag_to_item[tag] = item
        loc = item.get("locator") or {}
        prompt_sources.append(
            {
                "source_tag": tag,
                "source_type": item.get("source_type"),
                "title": item.get("title"),
                "period": loc.get("period_code") or loc.get("reporting_year") or loc.get("published_at") or "",
                "section": loc.get("section") or "",
                "passage": _compact_prompt_passage(item, has_bctc_digest=has_bctc_digest),
            }
        )

    recent_messages = (context or {}).get("_recent_messages") or []
    compact_history = [
        {"role": m.get("role", "user"), "text": str(m.get("content") or "")[:200]}
        for m in recent_messages[-4:]
        if isinstance(m, dict) and m.get("content")
    ]
    focus_code = ((context or {}).get("_investor_focus") or {}).get("focus")
    response_depth = plan.get("response_depth") or "STANDARD"
    user_payload = {
        "question": question,
        "intent": plan["intent"],
        "response_depth": response_depth,
        "companies": plan["companies"],
        "requested_periods": plan["periods"],
        "out_of_scope_kind": plan["out_of_scope_kind"],
        "investor_focus": focus_code,
        "recent_conversation": compact_history,
        "financial_digest": _join_digests_fairly(digests, max_chars=MAX_DIGEST_CHARS),
        "sources": prompt_sources,
    }

    max_out = 1200 if response_depth == "CONCISE" else 4096
    synth_limits = replace(
        limits,
        max_output_tokens=min(max_out, limits.max_output_tokens),
        read_timeout_seconds=min(45, int(limits.read_timeout_seconds)),
    )
    orig_limits = budget.limits
    request = {
        "systemInstruction": {"parts": [{"text": SYNTHESIS_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(user_payload, ensure_ascii=False)}]}],
        "generationConfig": {
            "temperature": 0.1,
            "candidateCount": 1,
            "maxOutputTokens": synth_limits.max_output_tokens,
            "responseMimeType": "application/json",
            "responseJsonSchema": copy.deepcopy(SYNTHESIS_SCHEMA),
        },
    }
    try:
        budget.limits = synth_limits
        scoped = _scoped_provider(provider, synth_limits)
        generated = await _generate_with_retry(scoped, request, budget, trace)
    except (GeminiError, PolicyError, Exception) as exc:
        logger.warning("ai_analyst_synthesis_failed (%s)", type(exc).__name__)
        return None
    finally:
        budget.limits = orig_limits

    payload = (generated or {}).get("payload")
    if not isinstance(payload, dict):
        return None
    raw_md = str(payload.get("answer_markdown") or "").strip()
    if not raw_md:
        return None

    cited_tags = [t for t in (payload.get("cited_sources") or []) if isinstance(t, str)]
    rendered_md, citations = _rebind_source_citations(raw_md, cited_tags, tag_to_item)
    used_provider = generated.get("provider", "gemini")

    return {
        "draft": rendered_md,
        "citations": citations,
        "provider_used": used_provider,
        "model_returned": generated.get("model_version"),
    }


async def answer_with_ai_orchestrator(
    service,
    question: str,
    session_id: str,
    context: dict | None,
    *,
    previous_result: dict | None = None,
    today: date,
) -> dict[str, Any] | None:
    """End-to-end AI-first turn handler. Returns None only on unexpected provider outage so caller can fall back."""
    if service.provider is None:
        return None

    trace: list[dict] = []
    plan = await plan_turn_with_ai(
        question,
        context,
        provider=service.provider,
        limits=service.limits,
        budget=service.budget,
        today=today,
        trace=trace,
    )
    if plan is None:
        return None

    intent = plan["intent"]
    companies = plan["companies"]

    # Clean next-turn persistent scope (never persist _recent_messages)
    base_context = {k: v for k, v in (context or {}).items() if not str(k).startswith("_") or k == "_investor_focus"}
    next_scope: dict[str, Any] = copy.deepcopy(base_context)
    if companies:
        next_scope["companies"] = list(companies)
    if plan["periods"]:
        next_scope["periods"] = [p.removesuffix("-YEAR") for p in plan["periods"]]
    source_type_map = {
        "FINANCIAL_DEEP": "BCTC",
        "SEGMENT_OR_REPORT": "BCTN",
        "ORG_AND_GRAPH": "BCTN",
        "PRICE_AND_TECHNICAL": "MARKET_ANALYSIS",
        "INVESTMENT_EVALUATION": "MARKET_ANALYSIS",
        "NEWS_AND_EVENTS": "NEWS",
        "COMPANY_OVERVIEW": "COMPANY_OVERVIEW",
    }
    if intent in source_type_map:
        next_scope["source_type"] = source_type_map[intent]
    next_scope.setdefault("reporting_entity", "UNKNOWN")

    # 1. Pure non-finance out-of-scope refusal
    if intent == "OUT_OF_SCOPE" and plan["out_of_scope_kind"] == "NON_FINANCE":
        msg = (
            "FinMind chuyên về phân tích dữ liệu tài chính, báo cáo doanh nghiệp, đồ thị quan hệ và thị trường chứng khoán Việt Nam. "
            "Bạn có thể hỏi về kết quả kinh doanh, cơ cấu doanh thu, ban lãnh đạo, giá & chỉ báo kỹ thuật hoặc tin tức của doanh nghiệp (ví dụ: FPT, VCB, MBB, TCB...)."
        )
        return {
            "request_id": str(uuid.uuid4()),
            "query_id": None,
            "execution_mode": "LIVE",
            "b1_decision": "UNSUPPORTED",
            "status": "UNSUPPORTED",
            "reason_code": "INTENT_OUT_OF_SCOPE",
            "message": msg,
            "scope": next_scope,
            "evidence_pack": None,
            "errors": [],
            "intent": {"label": "OUT_OF_SCOPE", "decision": "REFUSE", "source": "AI", "applied": True},
        }

    # 2. Genuine missing-company clarification (only when a company is strictly needed and completely absent)
    if intent == "CLARIFY" and not companies:
        clarify_msg = (
            plan["clarify_question"]
            or "Bạn muốn phân tích hay tra cứu thông tin cho mã doanh nghiệp nào (ví dụ: FPT, VCB, TCB, MBB, BID, CTG, CMG...)?"
        )
        return {
            "request_id": str(uuid.uuid4()),
            "query_id": None,
            "execution_mode": "LIVE",
            "b1_decision": "ASK_CLARIFICATION",
            "status": "ASK_CLARIFICATION",
            "reason_code": "MISSING_COMPANY",
            "message": clarify_msg,
            "clarification": clarify_msg,
            "clarification_options": [],
            "scope": next_scope,
            "evidence_pack": None,
            "errors": [],
            "intent": {"label": "CLARIFY", "decision": "ASK_CLARIFICATION", "source": "AI", "applied": True},
        }

    # 3. Collect multi-source evidence & pre-computed digests in parallel
    raw_evidence_items, digests = await collect_multi_source_bundle(service, plan, question, today)

    corpus_id = None
    index_id = None
    try:
        corpus_meta = await service.retriever._corpus()
        corpus_id = str(service.retriever.corpus_version_id)
        index_id = str(corpus_meta["index_version_id"])
    except Exception:
        corpus_id = None

    # Validate & build strict schema-1.1 / 1.2 / 1.3 evidence packs BEFORE synthesis so [1],[2] match 1-to-1
    from ..b1_answering.evidence.bundle import bundle_packs
    from ..b1_answering.evidence.market_contract import feed_pack

    corpus_items = [it for it in raw_evidence_items if it.get("verification_basis") != "FEED_SNAPSHOT_BINDING"]
    feed_snapshots = [
        it["snapshot"]
        for it in raw_evidence_items
        if it.get("verification_basis") == "FEED_SNAPSHOT_BINDING" and isinstance(it.get("snapshot"), dict)
    ]
    child_packs: list[dict] = []
    if corpus_items and corpus_id and index_id:
        c_pack = {
            "schema_version": "1.1",
            "query_id": str(uuid.uuid4()),
            "corpus_version_id": corpus_id,
            "data_version": {"kind": "INDEX", "id": index_id},
            "items": corpus_items,
            "retrieval_backend": "multi_source_ai",
        }
        try:
            prepare_evidence(c_pack)
            child_packs.append(c_pack)
        except Exception as exc:
            logger.debug("ai_corpus_pack_filtered (%s)", type(exc).__name__)
            valid_c = []
            for it in corpus_items:
                try:
                    prepare_evidence({**c_pack, "items": [it]})
                    valid_c.append(it)
                except Exception:
                    continue
            if valid_c:
                c_pack["items"] = valid_c
                child_packs.append(c_pack)

    if feed_snapshots:
        try:
            m_pack = feed_pack(feed_snapshots[:10])
            prepare_evidence(m_pack)
            child_packs.append(m_pack)
        except Exception as exc:
            logger.debug("ai_feed_pack_skipped (%s)", type(exc).__name__)

    pack = None
    evidence_packs_out = None
    if len(child_packs) > 1:
        pack = bundle_packs(child_packs)
        evidence_packs_out = pack["evidence_packs"]
    elif len(child_packs) == 1:
        pack = child_packs[0]
        evidence_packs_out = child_packs

    evidence_items = [it for p in child_packs for it in p.get("items") or []]

    # Check if company is outside FinMind's 10-company BCTC corpus and yielded nothing
    if (
        not evidence_items
        and not digests
        and companies
        and intent not in ("CONCEPT_EXPLANATION", "SYSTEM_META", "SCREENING", "INVESTMENT_EVALUATION")
    ):
        missing = [c for c in companies if c not in FULL_DATA_TICKERS]
        if missing:
            msg = (
                f"Kho dữ liệu chuyên sâu của FinMind hiện chưa có báo cáo tài chính/thường niên đã kiểm chứng cho **{', '.join(missing)}**. "
                f"Hiện hệ thống hỗ trợ đầy đủ BCTC, BCTN, Đồ thị tri thức và Lịch sử giá cho **10 mã**: {', '.join(FULL_DATA_TICKERS)}."
            )
            return {
                "request_id": str(uuid.uuid4()),
                "query_id": None,
                "execution_mode": "LIVE",
                "b1_decision": "NO_DATA",
                "status": "NO_DATA",
                "reason_code": "COMPANY_NOT_IN_CORPUS",
                "message": msg,
                "scope": next_scope,
                "evidence_pack": None,
                "errors": [],
            }
        return None  # Let legacy pipeline try if everything came back empty unexpectedly

    # 4. Synthesize analyst-grade answer with citations
    synthesized = await synthesize_analyst_answer(
        question,
        plan,
        evidence_items,
        digests,
        context,
        provider=service.provider,
        limits=service.limits,
        budget=service.budget,
        trace=trace,
    )
    if synthesized is None:
        return None

    valid_eids = {it["evidence_id"]: it for it in evidence_items}
    filtered_citations = [c for c in synthesized["citations"] if c["evidence_id"] in valid_eids]
    bound_claims = []
    for cite in filtered_citations:
        src_item = valid_eids[cite["evidence_id"]]
        first_line = next((ln.strip() for ln in str(src_item.get("passage") or "").splitlines() if ln.strip()), "")
        if first_line and first_line in src_item["passage"]:
            bound_claims.append({"text": first_line[:300], "evidence_ids": [cite["evidence_id"]]})

    query_id = pack["query_id"] if pack else None

    used_provider = synthesized["provider_used"]
    snapshot = service.budget.snapshot()
    trace.append(
        {
            "event": "ai_analyst_completed",
            "intent": intent,
            "sources_planned": plan["sources"],
            "evidence_items": len(evidence_items),
            "citations": len(filtered_citations),
            **snapshot,
        }
    )

    manifest = {
        "mode": "B1",
        "response_mode": "AI_ANALYST",
        "config_version": service.limits.version,
        "prompt_version": PROMPT_VERSION,
        "model_requested": service.limits.model,
        "model_returned": synthesized["model_returned"],
        "provider_used": used_provider,
        "retrieval_mode": "LIVE",
        "retrieval_backend": "multi_source_ai",
        "components": {
            "gemini": used_provider == "gemini",
            "openai": used_provider == "openai",
            "citation_binding": bool(filtered_citations),
            "support_quote_check": False,
            "numeric_source_check": True,
            "extractive_claim_check": False,
            "b3_evidence_gate": False,
            "b3_answer_verification": False,
            "tools": False,
        },
    }

    has_graph = "GRAPH" in plan["sources"]
    has_vector = any(s in plan["sources"] for s in ("BCTC_DB", "BCTN", "NEWS", "COMPANY_PROFILE"))
    route_label = "BOTH" if (has_graph and has_vector) else ("GRAPH" if has_graph else "VECTOR")

    result: dict[str, Any] = {
        "request_id": str(uuid.uuid4()),
        "query_id": query_id,
        "execution_mode": "LIVE",
        "b1_decision": "SEARCH",
        "status": "EVIDENCE_READY",
        "reason_code": "AI_ANALYST_READY",
        "message": synthesized["draft"],
        "scope": next_scope,
        "evidence_pack": pack,
        "evidence_packs": evidence_packs_out,
        "retrieval_backend": "multi_source_ai",
        "presentation": {"sources": "USED_LINKS" if filtered_citations else "HIDDEN"},
        "suggestions": _build_followup_suggestions(plan),
        "errors": [],
        "intent": {
            "label": intent,
            "decision": "SEARCH",
            "source": "AI",
            "applied": True,
        },
        "hybrid_router": {
            "route": route_label,
            "tasks": [{"adapter": s} for s in plan["sources"]],
            "graph_calls": 1 if has_graph else 0,
            "vector_calls": 1 if has_vector else 0,
        },
        "answering": {
            "status": "DRAFT_READY",
            "reason_code": "SUCCESS",
            "message": "Bản phân tích tổng hợp đa nguồn bởi AI, gắn trích dẫn trực tiếp.",
            "draft": synthesized["draft"],
            "claims": bound_claims,
            "citations": filtered_citations,
            "cautions": [],
            "presentation": None,
            "manifest": manifest,
            "trace": trace,
            "budget": snapshot,
        },
    }
    return result
