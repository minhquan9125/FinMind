"""Read-only corpus retrieval and B1 composition for the existing web chat.

Fixture grammar/registries are deliberately kept outside this production path.
Conversation state is a value persisted in the owner's existing JSON session.
"""
from __future__ import annotations

import asyncio
import calendar
from collections import OrderedDict
import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import uuid

from ..b1_answering.application.service import complete_retrieval
from ..core.usage_tracking import stage
from ..b1_answering.core.policy import Budget, Limits
from ..b1_answering.evidence.citations import CitationError, prepare_evidence
from ..b1_answering.evidence.live_contract import reporting_entity_matches
from ..documents import repository
from ..documents.chunk_reconstruction import ReconstructionError
from .retrieval_flow.conversation import _resolve_relative_periods, STOP_WORDS
from .retrieval_flow.history import VIETNAM
from .retrieval_flow.intent import _fold, _period, TICKERS


def _vn_today() -> date:
    return datetime.now(VIETNAM).date()
from .clarifications import apply_clarification, metric_group, resolve_reply
from .market_dialogue import article_query, calendar_day, news_reference, article_content_request
from .context_policy import question_context
from .input_normalization import normalize_user_text, conversational_words, registered_symbols
from .market_dates import price_date_request, relative_market_range, temporal_reply
from .metric_vocabulary import (CURATED, find_metrics, label as metric_label, plain, point_in_time_codes,
                                vocabulary_words, without_metrics)
from . import intent_gate_v2 as intent_gate
from .source_intent import company_overview_question
from .conversation_actions import is_list_followup, is_contextual_overview, profile_detail_question
import logging

logger = logging.getLogger(__name__)
INTENT_TIMEOUT_SECONDS = 3  # classify_intent is ~0.1 s once the model is loaded; a cold model must not stall the chat
OUT_OF_SCOPE_MESSAGE = ('FinMind chỉ cung cấp dữ liệu và phân tích có nguồn; không đưa khuyến nghị mua bán, '
                        'dự báo giá, giá mục tiêu hay trả lời câu hỏi ngoài lĩnh vực tài chính doanh nghiệp.')
# shortcut: a label that overrides a clarification is turned into the canonical question the rules already
# route (one company only); questions needing more slots (period, focus, several companies) wait for the slot layer.
_CANONICAL_QUESTION = {'ANALYSIS': 'phân tích {}', 'PRICE': 'giá {} hôm nay', 'NEWS': 'tin {} hôm nay',
                       'COMPANY_OVERVIEW': 'thông tin công ty {}'}
# A label only Gemini vouches for may refuse or open the analysis (which covers price, indicators and news);
# it may not swap the question for a narrower canonical one (Huyền's 07.2 test: RSI answered with price/news).
AI_REROUTE_LABELS = frozenset({'ANALYSIS'})
# Canonical questions are about today: never use one when the user named or pointed at another time
# (full-stack 07.2 run: "chỉ báo RSI ngày đó" became today's analysis).
_TIME_REFERENCE = re.compile(r'\b(?:19|20)\d{2}\b|\b\d{1,2}[/-]\d{1,2}\b|\bquy\s*[1-4]\b|\bhom qua\b'
                             r'|\b(?:ngay|hom|tuan|thang|quy|nam|phien|ky)\s+(?:do|ay|kia|truoc)\b')
_GREETING = re.compile(r'(?:xin )?chao(?: ban)?(?: finmind)?|(?:hello|hi)(?: finmind)?')

V4_CORPUS = '33d33730-0f0a-5274-a7f8-8d32a6be07e8'
MODEL = 'BAAI/bge-m3@5617a9f61b02'
_embedding_lock = threading.Lock()
# The vocabulary (curated aliases plus the ingestion catalog) lives in metric_vocabulary; the name
# METRIC_ALIASES is kept for the modules that import the curated part from here.
METRIC_ALIASES = CURATED
POINT_METRICS = frozenset({'TOTAL_ASSETS', 'CASH_AND_CASH_EQUIVALENTS', 'SHORT_TERM_LOANS_AND_FINANCE_LEASES',
                 'LONG_TERM_LOANS_AND_FINANCE_LEASES', 'CURRENT_LIABILITIES', 'NON_CURRENT_LIABILITIES',
                 'CHARTER_CAPITAL', 'RETAINED_EARNINGS', 'TOTAL_LIABILITIES', 'TOTAL_EQUITY'}) | point_in_time_codes()


def _company_reply(norm, companies):
    """A company-only correction, not a new question naming that company."""
    if not companies:
        return False
    from .hybrid_router.decision_engine import DEFAULT_COMPANIES
    aliases = list(companies) + [alias for alias, ids in DEFAULT_COMPANIES.items()
                                if any(symbol in companies for symbol in ids)]
    company = '(?:' + '|'.join(re.escape(_fold(a)) for a in sorted(aliases, key=len, reverse=True)) + ')'
    from .followup_scope import company_continuation
    return company_continuation(norm,companies,DEFAULT_COMPANIES) or bool(re.fullmatch(
        r'(?:(?:the )?con |doi sang |chuyen sang |quay lai )?(?:ma |cong ty )?'
        + company + r'(?: (?:nam )?(?:19|20|21)\d{2})?(?: (?:thi )?sao)?[ .?!]*', norm))


def _keep_metric(norm):
    return bool(re.search(r'\bgiu (?:nguyen )?chi tieu\b', norm)
                and not re.search(r'\b(?:khong|dung) giu\b', norm))


def _live_period(norm, metric, scope):
    """Resolve explicit quarter/year slots even across words or follow-up turns."""
    quarters = set(re.findall(r'\b(?:quy|q)\s*(\d+)\b', norm))
    years = set(re.findall(r'\b(?:19|20|21)\d{2}\b', norm))
    if quarters and (len(quarters) > 1 or any(not 1 <= int(q) <= 4 for q in quarters) or len(years) > 1):
        scope.pop('_pending_quarter', None)
        scope.pop('_pending_ytd', None)
        return None, 'AMBIGUOUS_PERIOD'
    if quarters and not years and scope.get('source_type') == 'BCTC':
        # Only a follow-up/slot reply inherits a year. A new complete question
        # naming a quarter still asks for its year, rather than assuming today.
        continuation = (re.match(r'^(?:the )?con\b', norm)
                        or re.fullmatch(r'(?:quy|q)\s*\d+[ .?!]*', norm)
                        or re.search(r'\bcung nam\b', norm))
        prior_years = {p[:4] for p in scope.get('periods', [])
                       if re.fullmatch(r'\d{4}(?:-Q[1-4]|-\d{2}-\d{2})?', p)}
        if continuation and len(prior_years) == 1:
            years = prior_years
    whole_year = bool(re.search(r'\b(?:ca nam|toan nam)\b', norm))
    pending = scope.get('_pending_quarter')
    quarter = next(iter(quarters)) if quarters else str(pending) if pending and not whole_year else None
    if quarter and years:
        if len(years) != 1:
            return None, 'AMBIGUOUS_PERIOD'
        ytd = 'luy ke' in norm or (not quarters and scope.get('_pending_ytd', False))
        scope.pop('_pending_quarter', None)
        scope.pop('_pending_ytd', None)
        return _period(f"quy {quarter}/{next(iter(years))}"+(' luy ke' if ytd else ''),
                       'TOTAL_ASSETS' if metric in POINT_METRICS else metric)
    if quarters:
        scope['_pending_quarter'] = int(quarter)
        scope['_pending_ytd'] = 'luy ke' in norm
        scope.pop('periods', None)
        scope.pop('measure_basis', None)
        return None, None
    if years or whole_year:
        scope.pop('_pending_quarter', None)
        scope.pop('_pending_ytd', None)
    return _period(norm, 'TOTAL_ASSETS' if metric in POINT_METRICS else metric)


def _company_current_symbols(text):
    """Recognize company + current-time alone, without inventing a subject."""
    from .hybrid_router.decision_engine import DEFAULT_COMPANIES
    names = {s.lower(): (s,) for s in set(TICKERS) | set(registered_symbols())}
    names.update(DEFAULT_COMPANIES)
    norm = _fold(text).strip(' .?!')
    for name in sorted(names, key=len, reverse=True):
        if re.fullmatch(r'(?:con\s+)?(?:' + re.escape(name) +
                        r')\s+(?:hom nay|hien tai|moi nhat|hn|hnay)(?:\s+thi sao)?', norm):
            return list(names[name])
    return []


def _market_intent(norm, context, today):
    if _company_current_symbols(norm):
        prior = (context or {}).get('_market_request') or {}
        if prior.get('kind') in ('QUOTE', 'NEWS'):
            # A daily follow-up continues the subject, never a selected old article.
            return {'kind': prior['kind'], 'day': calendar_day(norm, today) or today.isoformat(),
                    'action': 'LIST', 'current': True}
    article_request = article_content_request(norm, today)
    if article_request:
        return article_request
    query = article_query(norm)
    if query:
        return {'kind': 'NEWS', 'day': None, 'action': 'SUMMARY' if 'tom tat' in norm else 'DETAIL', 'query': query}
    plain_event_news = bool(
        re.search(r'\bsu kien\b', norm)
        and not re.search(
            r'\b(?:bi bat|bat giu|khoi to|dieu tra|truy to|tam giam|thanh tra|vu chay|'
            r'anh huong|tac dong|bctc|bctn|bao cao|thuong nien|tham gia|lien quan)\b',
            norm,
        )
    )
    news = bool(re.search(r'\b(?:tin tuc|tin|news)\b', norm) or plain_event_news)
    # "đánh giá" (evaluate) is not "giá" (price).
    priced = re.sub(r'\b(?:danh|dinh) gia\b', ' ', norm)  # "định giá" (valuation) is not "giá" either
    short_price = re.search(r'\bgia\s+([a-z]{3})\b', priced)
    price = bool(re.search(r'\b(?:gia co phieu|thi gia|gia hien tai|gia hom nay|gia ra sao|gia bao nhieu|gia nhu (?:the )?nao)\b', priced)
                 or (short_price and short_price[1] not in {'von', 'tri', 'cua', 'ban', 'mua', 'dat', 'san', 'cao', 'day', 'goc'}))
    causal = bool(re.search(
        r'\b(?:vi sao|tai sao|nguyen nhan|do dau|ly do|tac dong|anh huong|he qua)\b', norm
    ))
    explicit_trend = bool(re.search(r'\bky thuat\b|\bxu huong (?:gia|co phieu|ma)\b', norm))
    latest_company_overview = bool(
        re.search(r'\b(?:du lieu|cap nhat|dien bien)\s+(?:moi nhat|gan nhat|hien tai)\b', norm)
        and not re.search(
            r'\b(?:he thong|finmind|kho du lieu|lay tu dau|nguon nao|den ngay nao|nhung ma|bao nhieu ma)\b',
            norm,
        )
    )
    trend = bool(re.search(
        r'\b(?:dao nay|gan day|tinh hinh|khoi sac|trien vong|bien dong|the nao)\b', norm
    ) or explicit_trend or latest_company_overview or (
        # "phan tich fpt" asks for an analysis, not a metric; questions about a report's content stay with reports.
        re.search(r'\b(?:phan tich|danh gia|manh hay yeu|manh yeu)\b', norm)
        and not re.search(r'\b(?:bctc|bctn|bao cao|thuong nien|thuyet minh|chien luoc|tai lieu)\b', norm)
    ))
    # "bữa giờ/bữa h", "hỗm rồi/hỗm roài", "hỗm giờ/hỗm h" are regional ways of saying "dạo này".
    trend = trend or bool(re.search(r'\b(?:bua gio|bua h|hom roi|hom roai|hom gio|hom giuo|hom h)\b', norm))
    dated = bool(re.search(r'\b(?:quy|thang|nam|ngay)\s+\d|\b(?:19|20|21)\d{2}\b', norm))
    current = bool(re.search(r'\b(?:hom nay|hien tai|moi nhat|moi|bay gio|hn|hnay|nay)\b', norm))
    day = calendar_day(norm, today)
    explicit_list = bool(re.search(r'\b(?:liet ke|danh sach)\b', norm))
    action = 'SUMMARY' if (
        re.search(r'\b(?:tom tat|tong hop|diem tin)\b', norm)
        or (plain_event_news and not explicit_list)
    ) else 'LIST'
    prior = (context or {}).get('_market_request')
    # "chi tiết hơn", "nói rõ hơn" right after an analysis asks for that analysis again, in full detail.
    from .context_policy import DETAIL_FOLLOWUP
    if prior and prior.get('kind') == 'ANALYSIS' and re.search(DETAIL_FOLLOWUP, norm):
        return {**copy.deepcopy(prior), 'day': today.isoformat(), '_detail_followup': True}
    if prior and prior.get('kind') == 'NEWS' and is_list_followup(norm):
        request = {**copy.deepcopy(prior), 'action': 'LIST'}
        request.pop('query', None)  # A selected article is no longer the list subject.
        return request
    financial = metric_group(norm) or any(_fold(a) in norm for aliases in METRIC_ALIASES.values() for a in aliases)
    market_context = bool(re.search(
        r'\b(?:thi truong|thi truong chung khoan|chung khoan|ttck|tt|ck|vni|vn ?index|vnindex)\b', norm
    ))
    daily_digest_language = bool(re.search(
        r'\b(?:bien dong|co bien|co gi moi|co gi hot|co gi hay|tin moi|tin nong|tin noi bat|'
        r'diem tin|tong hop|do lua|rung lac|co song|day song|sap|lao doc|bung no|'
        r'co drama|co chuyen gi|co tin gi|nong gi|len xuong|bat thuong|xanh|do|the nao|nhu nao)\b', norm
    ))
    if market_context and current and daily_digest_language and not financial:
        return {
            'kind': 'NEWS', 'day': day or today.isoformat(), 'action': 'SUMMARY',
            'market_wide': True,
        }
    # "phân tích / sức khỏe tài chính" asks for the verified BCTC health, not one metric.
    financial_analysis = bool(re.search(r'\b(?:tai chinh|bctc)\b', norm)
                              and re.search(r'\b(?:phan tich|danh gia|tinh hinh|suc khoe|manh hay yeu|manh yeu)\b', norm)
                              and not re.search(r'\b(?:bctn|thuong nien|thuyet minh|chien luoc|tai lieu)\b', norm))
    # shortcut: dated questions stay with reports, since health covers the latest period only; add a period to lift it.
    if ((trend or financial_analysis) and not financial and not news and (not price or causal or explicit_trend)
            and not re.search(r'\b(?:nam|quy|thang)\s+\d|\b(?:19|20|21)\d{2}\b', norm)):
        from .investor_focus import focus_from_words
        # The question's own words win; otherwise the style the user stated earlier in this chat.
        worded = 'FINANCIAL' if financial_analysis else 'TECHNICAL' if explicit_trend else focus_from_words(norm)
        remembered = ((context or {}).get('_investor_focus') or {}).get('focus')
        focus, source = ((worded, 'QUESTION') if worded else (remembered, 'STATED') if remembered else ('STOCK', 'DEFAULT'))
        return {'kind': 'ANALYSIS', 'day': today.isoformat(), 'action': 'ANALYSIS', 'focus': focus,
                'focus_source': source}
    company_selection = (norm.isdigit() and
                         str(((context or {}).get('_clarification_state') or {}).get('id', '')).startswith('company:'))
    if not financial and not news and not company_selection:
        relative_range = relative_market_range(norm, today) if price else None
        if relative_range:
            return relative_range
        partial = price_date_request(norm, prior, explicit_price=price)
        if partial: return partial
    if (day is None and re.search(r'\b(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b', norm)
            and (price or (prior and prior.get('kind') == 'QUOTE'))):
        return {'kind': 'QUOTE', 'day': None, 'action': 'LIST', 'invalid_date': True}
    if day and prior and re.fullmatch(r'(?:con\s+)?(?:(?:hom|ngay)\s+)?(?:hom nay|hom qua|hom kia|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})(?:\s+thi sao)?', norm.rstrip(' .?!')):
        request = {**copy.deepcopy(prior), 'day': day}
        request.pop('current', None)
        if prior.get('kind') == 'QUOTE' and day == today.isoformat() and current:
            request['current'] = True
        return request
    market_day = day and (price or re.search(r'\bhom (?:nay|qua|kia)\b', norm) or day == today.isoformat())
    if (news or price) and (not dated or market_day):
        if price or news:
            if price and causal:
                return {'kind': 'ANALYSIS', 'day': day, 'action': 'ANALYSIS'}
            request = {'kind': 'QUOTE' if price else 'NEWS', 'day': day, 'action': action}
            if price and current and (day is None or day == today.isoformat()):
                request['current'] = True
            return request
    financial = metric_group(norm) or any(_fold(a) in norm for aliases in METRIC_ALIASES.values() for a in aliases)
    followup = (_company_reply(norm,list(set(TICKERS)|set(registered_symbols())))
                or (prior and prior.get('kind')=='NEWS' and norm in ('fireant','cafef'))
                or (bool((context or {}).get('_clarification_state')) and bool(re.fullmatch(r'[1-9]',norm))))
    if prior and not news and not price and not dated and not financial:
        if norm in ('hom nay', 'hien tai', 'moi nhat'):
            return {**copy.deepcopy(prior), 'day': today.isoformat() if norm == 'hom nay' else None,
                    'current': prior.get('kind') == 'QUOTE'}
        if prior['kind'] == 'NEWS' and re.fullmatch(r'(?:tom tat|tong hop)(?: lai| di| giup toi)?', norm):
            return {**copy.deepcopy(prior), 'action': 'SUMMARY'}
        if followup:
            return copy.deepcopy(prior)
    return None


def annual_requested(norm, context=None):
    if re.search(r'\b(?:theo|trong|ve|doc|tim|xem)\s+(?:bai(?: viet| bao)?|tin(?: tuc)?)\b|\bbai\s+[“"‘]',norm):
        return False  # a report mentioned by an article is not the requested source
    if re.search(r'\b(?:bctn|bao cao thuong nien|annual report)\b', norm):
        return True
    from .source_intent import generic_annual_report
    if generic_annual_report(norm):return True
    report_content = bool(re.search(r'\b(?:ke hoach|chien luoc|dinh huong|thuyet minh|chinh sach|giai trinh)\b', norm))
    financial = bool(find_metrics(norm) or metric_group(norm)
                     or re.search(r'\bloi nhuan\b', norm)) and not report_content
    # "đánh giá chiến lược" still refers to the report, not the stock-price path.
    price_text = re.sub(r'\b(?:danh|dinh) gia\b', '', norm)
    new_source = re.search(r'\b(?:bctc|bao cao tai chinh|tin|news|gia co phieu|thi gia)\b', norm)
    new_price = re.search(r'\bgia\s+(?:[a-z]{3}\b|hom nay|hien tai|bao nhieu)', price_text)
    return bool((context or {}).get('source_type') == 'BCTN'
                and (context or {}).get('_annual_question')
                and not new_source and not new_price and not financial)


def _annual_company_question(question, previous, companies):
    """Keep the prior subject, replacing its company mentions for retrieval."""
    old = previous.get('companies') or []
    if len(old) != 1 or len(companies) != 1 or old == companies:
        return question
    from .hybrid_router.decision_engine import DEFAULT_COMPANIES
    aliases = [old[0]] + [alias for alias, ids in DEFAULT_COMPANIES.items() if ids == (old[0],)]
    # Match folded aliases but replace slices of the original, accented query.
    # Folding individual characters preserves offsets (Vietnamese uses NFC here).
    folded = ''.join(_fold(char) if char.strip() else char for char in question)
    pattern = r'\b(?:' + '|'.join(re.escape(_fold(a)) for a in sorted(aliases, key=len, reverse=True)) + r')\b'
    for match in reversed(list(re.finditer(pattern, folded))):
        question = question[:match.start()] + companies[0] + question[match.end():]
    return question


def _bare_report_label(norm, companies):
    """True when the user only typed report type labels (e.g. 'Báo cáo tài chính (BCTC) & Báo cáo thường niên (BCTN)') without asking a topic."""
    cleaned = norm
    for phrase in (
        'bao cao tai chinh', 'bao cao thuong nien', 'annual report',
        'financial statement', 'bctc', 'bctn',
        'cua', 'cho', 'xem', 'doc', 'tim', 'tra cuu', 've', 'va', 'hoac', 'hay',
        'nam', 'moi nhat', 'gan nhat', 'hien tai', 'cong ty', 'tap doan', 'ngan hang', 'ma',
    ):
        cleaned = re.sub(rf'\b{phrase}\b', ' ', cleaned)
    for sym in (companies or ()):
        cleaned = re.sub(rf'\b{re.escape(sym.lower())}\b', ' ', cleaned)
    cleaned = re.sub(r'\b(?:19|20|21)\d{2}\b', ' ', cleaned)
    cleaned = re.sub(r'[^a-z0-9]+', ' ', cleaned).strip()
    return not cleaned


def annual_scope(text, norm, scope, previous):
    """Report year is independent of publication dates and metric row codes."""
    previous = previous or {}
    anchors = re.findall(r'\b(?:bctn|bao cao thuong nien|annual report)(?:\s+(?:cua\s+)?[a-z]{3})?(?:\s+nam)?\s+((?:19|20|21)\d{2})\b', norm)
    years = list(dict.fromkeys(anchors or re.findall(r'\b(?:19|20|21)\d{2}\b', norm)))
    if re.search(r'\b(?:so sanh|doi chieu)\b', norm):
        years = list(dict.fromkeys(re.findall(r'\b(?:19|20|21)\d{2}\b', norm)))
    company_followup = _company_reply(norm, scope.get('companies'))
    if company_followup and len(previous.get('companies') or []) > 1:
        scope.pop('_annual_question', None)
        return ('ASK_CLARIFICATION', 'AMBIGUOUS_CONTEXT',
                'Câu trước có nhiều công ty. Bạn muốn thay công ty nào hay hỏi riêng mã mới? Vui lòng nêu lại chủ đề cần xem.')
    bare_report = _bare_report_label(norm, scope.get('companies'))
    bare_annual_followup = bool(
        bare_report and previous.get('source_type') == 'BCTN' and previous.get('_annual_question')
        and not re.search(r'\b(?:bctc|bao cao tai chinh)\b', norm)
    )
    followup = bool(company_followup or bare_annual_followup or is_list_followup(norm) or re.fullmatch(r'(?:(?:the )?con\s+)?(?:nam\s+)?(?:19|20|21)\d{2}(?: thi sao)?[ ?!.]*', norm)
                    or (not previous.get('companies') and previous.get('_annual_question')
                        and re.fullmatch(r'[a-z]{3}[ ?!.]*', norm)))
    query = previous.get('_annual_question') if followup else text
    if company_followup and query:
        query = _annual_company_question(query, previous, scope['companies'])
    if followup and years:
        for old in previous.get('periods') or []:
            if re.fullmatch(r'\d{4}', old):
                query = re.sub(r'\b'+old+r'\b', years[0], query or text)
    for key in list(scope):
        if key.startswith('_pending_') or key in ('_metric_candidates', 'publisher', '_market_request',
                '_hybrid_context', 'graph_relations', 'graph_time_scope', 'measure_basis'):
            scope.pop(key, None)
    scope.update(source_type='BCTN', topic='ANNUAL_REPORT_TOPIC', metric_code=None,
                 reporting_entity='UNKNOWN', _annual_question=query or text)
    prior_years = [p for p in previous.get('periods') or [] if re.fullmatch(r'\d{4}', p)]
    latest = bool(re.search(r'\b(?:moi nhat|gan nhat|ky moi nhat)\b', norm))
    scope['periods'] = years or (prior_years if not latest and previous.get('source_type') == 'BCTN'
        and (company_followup or not previous.get('companies') or scope.get('companies') == previous.get('companies')) else []) or ['LATEST_AVAILABLE_PERIOD']
    if not scope.get('companies'):
        return 'ASK_CLARIFICATION', 'MISSING_COMPANY', 'Bạn muốn tra báo cáo thường niên của công ty nào?'
    if len(scope['companies']) > 2 or len(scope['periods']) > 2:
        return 'ASK_CLARIFICATION', 'SCOPE_TOO_LARGE', 'Vui lòng hỏi tối đa hai công ty và hai năm báo cáo mỗi lần.'
    if len(years) > 1 and not re.search(r'\b(?:so sanh|doi chieu)\b', norm):
        return 'ASK_CLARIFICATION', 'AMBIGUOUS_ANNUAL_YEAR', 'Bạn muốn tra báo cáo thường niên của năm nào?'
    if bare_report and not bare_annual_followup:
        scope.pop('_annual_question', None)
        company_label = ', '.join(scope['companies'])
        return (
            'ASK_CLARIFICATION',
            'MISSING_ANNUAL_TOPIC',
            f'Bạn muốn xem chỉ tiêu tài chính hoặc nội dung cụ thể nào trong báo cáo của {company_label}? '
            f'Hãy chọn một gợi ý bên dưới hoặc nêu rõ mục cần tra cứu.',
        )
    return 'SEARCH', 'ANNUAL_REPORT_SCOPE_READY', 'Đang tìm nội dung trong báo cáo thường niên đúng công ty và năm báo cáo.'


_FUNCTION_WORDS = STOP_WORDS | set(
    'la bao nhieu gi nao cua trong nam quy thang ngay tai thoi diem theo va cac nhung co duoc da dang se khong '
    'hay cho biet toi minh ban xin hoi ve thi ma voi tu den o ra lam sao ai dau khi nay do kia a nhe giup xem '
    'tra cuu thong tin cong ty tap doan ngan hang phan tram so lieu con mot hai ba'.split())


def _is_open_question(norm, scope):
    """True for a real question (three or more content words), not a bare company, period or reply."""
    tickers = {symbol.lower() for symbol in scope.get('companies') or []}
    words = {word for word in re.findall(r'[a-z]+', plain(norm))
             if len(word) > 1 and word not in _FUNCTION_WORDS and word not in tickers}
    return len(words) >= 3


def content_fallback_scope(question, decision):
    """A complete non-metric question can search text without guessing a metric.

    Explicit source requests, financial slot ambiguity and graph questions keep
    their existing contracts. Candidate documents still require grounded claims.
    """
    norm = _fold(question)
    from .hybrid_router.intent_policy import GRAPH_TERMS, contains
    # Relationship routing owns these questions; its own verified-text fallback
    # runs only after graph lookup, with the relationship/time filters intact.
    if contains(norm, GRAPH_TERMS):
        return None
    if is_list_followup(question) or is_contextual_overview(question):
        return None
    scope = decision['scope']
    inferred_report = (decision['reason_code']=='ANNUAL_REPORT_SCOPE_READY'
                       and not re.search(r'\b(?:bctn|bao cao|annual report)\b', norm))
    if decision['reason_code']!='MISSING_METRIC' and not inferred_report:
        return None
    if (not scope.get('companies') or len(scope['companies'])!=1
            or not _is_open_question(norm, scope) or find_metrics(norm) or metric_group(norm)
            or re.search(r'\b(?:bctn|bctc|bao cao tai chinh|bao cao thuong nien|'
                         r'chu tich|giam doc|hdqt|hoi dong quan tri|co dong|cong ty con|'
                         r'cong ty lien ket|so huu|hop tac)\b', norm)):
        return None
    periods = list(scope.get('periods') or ['LATEST_AVAILABLE_PERIOD'])
    return dict(companies=list(scope['companies']),periods=periods,
                source_type='CONTENT',metric_code=None,reporting_entity='UNKNOWN',
                topic='CONTENT_QUESTION',_content_question=question)


def analyze_live(text, context=None, *, today=None):
    """Resolve explicit slots and follow-ups without generating values or SQL."""
    today = today or datetime.now(timezone(timedelta(hours=7))).date()
    current_companies = _company_current_symbols(text)
    if current_companies:
        prior = (context or {}).get('_market_request') or {}
        if prior.get('kind') not in ('QUOTE', 'NEWS'):
            label = ', '.join(current_companies)
            return dict(decision='ASK_CLARIFICATION', reason_code='AMBIGUOUS_MARKET_SUBJECT',
                        message=f'Bạn muốn xem giá cổ phiếu {label} hay tin tức {label} hôm nay?',
                        scope={'companies': current_companies, 'periods': [today.isoformat()]},
                        clarification_options=[
                            {'id': '1', 'label': 'Giá cổ phiếu',
                             'reply': f'Giá {label} hôm nay', 'description': ''},
                            {'id': '2', 'label': 'Tin tức',
                             'reply': f'Tin tức {label} hôm nay', 'description': ''}])
        context = {'companies': current_companies, '_market_request': copy.deepcopy(prior)}
    context = question_context(text, context, today)
    raw_market_request = _market_intent(_fold(text), context, today)
    text = normalize_user_text(text, context)
    # Normalized Telex/abbreviations contain the reliable date and action.
    # Raw intent is only a fallback; otherwise partial raw matches discard them.
    market_request = _market_intent(_fold(text), context, today) or raw_market_request
    norm = _fold(_resolve_relative_periods(text, today, prior_periods=(context or {}).get('periods')))
    norm = resolve_reply(norm, context)
    quarter_words = {'mot': '1', 'hai': '2', 'ba': '3', 'bon': '4', 'tu': '4'}
    norm = re.sub(r'\bquy\s+(mot|hai|ba|bon|tu)\b',
                  lambda match: 'quy ' + quarter_words[match[1]], norm)
    annual = annual_requested(norm, context)
    from .hybrid_router.intent_policy import PROFILE_TERMS, contains
    # "chi tiết hơn về FPT" after an analysis is that analysis again, not a company-profile question.
    detail_followup = (market_request or {}).pop('_detail_followup', False)
    if annual or (contains(norm, PROFILE_TERMS) and not detail_followup and (market_request or {}).get('action') != 'DETAIL'):
        market_request = None
    scope = copy.deepcopy(context or {})
    language = conversational_words()
    registered = registered_symbols()
    # Repair scopes persisted by the old heuristic (e.g. 'như' -> NHU).
    # A real catalog ticker that overlaps a language word remains available.
    if scope.get('companies'):
        scope['companies'] = [symbol for symbol in scope['companies']
                              if symbol in registered or symbol.lower() not in language]
    decision = {'decision': 'ASK_CLARIFICATION', 'scope': scope, 'message': '', 'reason_code': 'MISSING_SCOPE'}
    def finish(branch, reason, message):
        if scope.get('source_type') != 'BCTN':
            scope.pop('_annual_question', None)
            if scope.get('topic') == 'ANNUAL_REPORT_TOPIC':
                scope.pop('topic', None)
        if scope.get('source_type') == 'BCTC':
            for key in ('topic', '_hybrid_context', 'graph_relations', 'graph_time_scope',
                        'person_name', 'position_code', 'event_type', 'relation_types', 'relation_direction',
                        'entity_mentions', 'operation', 'targets', 'route_hint'):
                scope.pop(key, None)
        decision.update(decision=branch, reason_code=reason, message=message)
        return apply_clarification(decision, context, today or _vn_today())
    if norm in ('/moi', '/new'):
        decision['scope'] = {}
        return finish('ASK_CLARIFICATION', 'NEW_CONVERSATION', 'Đã bắt đầu câu hỏi mới. Bạn muốn xem mã, chỉ tiêu hoặc tin tức nào?')
    if re.fullmatch(r'(?:nguon(?: dau| o dau| nao|(?: cua)? cau (?:tra loi )?(?:truoc|vua roi))?|xem nguon|cho (?:toi |minh |t )?xem nguon|trich dan(?: dau| nao)?)', norm.rstrip(' .?!')):
        return finish('RESOLVE_REFERENCE', 'SOURCE_REFERENCE', 'Xem nguồn của câu trả lời trước.')
    if re.search(r'\b(?:nen mua|nen ban|gia muc tieu|tu van dau tu|should i buy|should i sell)\b', norm):
        return finish('UNSUPPORTED', 'UNSUPPORTED_ADVICE', 'Chức năng này không cung cấp tư vấn mua bán.')
    if not annual and not market_request and re.search(r'\b(?:gia co phieu|gia dong cua|gia mo cua|khoi luong giao dich|gia muc tieu)\b', norm):
        return finish('UNSUPPORTED', 'PRICE_QUERY_SEPARATE', ('Mình trả lời được giá lịch sử theo ngày của các mã có trong dữ liệu, ví dụ: "Giá đóng cửa VCB ngày 15/6/2026". '
                      'Mã hoặc ngày bạn hỏi chưa có dữ liệu giá, hoặc câu hỏi chưa nêu rõ mã và ngày.'))
    quarters = re.findall(r'\b(?:quy|q)\s*(\d+)\s*[/ -]?\s*((?:19|20|21)\d{2})\b', norm)
    canonical_quarters = re.findall(r'\b((?:19|20|21)\d{2})-q(\d+)\b', norm)
    if not annual and (any(not 1 <= int(q) <= 4 for q, _ in quarters)
            or any(not 1 <= int(q) <= 4 for _, q in canonical_quarters)
            or len(set(quarters)) > 1 or len(set(canonical_quarters)) > 1):
        scope.pop('periods', None)
        scope.pop('_pending_quarter', None)
        scope.pop('_pending_ytd', None)
        return finish('ASK_CLARIFICATION', 'AMBIGUOUS_PERIOD', 'Bạn muốn xem quý nào? Vui lòng nêu một kỳ hợp lệ từ quý 1 đến quý 4.')
    from .input_normalization import company_token_text
    company_norm = _fold(_resolve_relative_periods(company_token_text(text), today))
    company_norm = resolve_reply(company_norm, context)
    company_norm = re.sub(r'\bquy\s+(mot|hai|ba|bon|tu)\b',
                          lambda match: 'quy ' + quarter_words[match[1]], company_norm)
    companies = [s for s in (*TICKERS, 'SSI', 'CTR', 'VNM', 'MSN', 'NLG') if re.search(r'\b'+s.lower()+r'\b', company_norm)]
    reserved = {'BCTC', 'BCTN', 'YTD', 'VND', 'USD', 'EUR', 'UBND', 'CTCP', 'TNHH',
                'NEWS', 'CASH', 'TOTAL', 'CAFEF', 'LNST', 'LNTT', 'HDQT', 'HDTV', 'BKS', 'BGD', 'BDH'}
    ticker_stop = STOP_WORDS | {'mot', 'cuoi', 'thuan', 'nhat', 'rieng', 'hop', 'ngan', 'dai',
                              'thu', 'phi', 'tuc', 'cafef', 'news', 'trong', 'tai', 'ky',
                              'von', 'loi', 'lai', 'tong', 'vay', 'thue', 'dong', 'tien',
                              'hom', 'hien', 'nay', 'nhieu', 'bao', 'moi', 'nhat', 'khong',
                              'tap', 'doan', 'nhom', 'cty'}
    # A ticker is plain ASCII letters, so any word the user typed with Vietnamese diacritics ("Tập" in
    # "Tập đoàn FPT") is ordinary language, never a symbol, once folded.
    ticker_stop |= {_fold(word) for word in re.findall(r'\w+', text) if not word.isascii()}
    ticker_stop |= vocabulary_words()
    # Capital letters alone do not make a company. A registered symbol is one. Otherwise the token must not
    # be a term the router already knows is no company (EPS, ROE, CFO, HOSE ...), a word of a metric name,
    # or an abbreviation given in brackets after the phrase it abbreviates ("... trên cổ phiếu (EPS)").
    from .hybrid_router.decision_engine import DEFAULT_COMPANIES, NON_COMPANY_CODES
    explicit_tickers={token.upper()for token in re.findall(
        r'\b(?:gia|co phieu|ma ck|ma|cong ty)\s+([a-z]{3,5})\b',company_norm)
        if token.upper()in registered}
    glosses, initialisms = set(), set()
    for before, token in re.findall(r'((?:\S+\s+){1,6})\(\s*([A-Z]{2,6})\s*\)', text):
        glosses.add(token)
        # "Tổng tài sản (TTS)": the letters are the initials of the words before the bracket, so this is an
        # abbreviation of that phrase even when the same letters happen to be a listed symbol.
        if ''.join(word[0] for word in _fold(before).split()[-len(token):]).upper() == token:
            initialisms.add(token)
    companies += [s for s in re.findall(r'\b[A-Z]{3,5}\b', company_token_text(text))
                  if s not in reserved and s not in companies and (s not in NON_COMPANY_CODES or s in explicit_tickers) and s not in initialisms
                  and (s in registered or not (s in glosses or s.lower() in ticker_stop))]
    # Companies are also named by name ("Vinamilk", "Hòa Phát"); the router's name table is the shared source.
    for alias, symbols in DEFAULT_COMPANIES.items():
        if (len(alias) > 3 or alias in ('cmc', 'mb')) and re.search(r'\b' + re.escape(alias) + r'\b', company_norm):
            ticker_stop |= set(alias.split())        # the words of a name are not a second, made-up symbol
            if symbols[0] not in companies:
                companies.append(symbols[0])
    # A known brand alias such as BIDV is not a second stock ticker beside BID.
    # Keep genuinely unknown symbols, but let the shared registry canonicalize
    # aliases before company-count checks and retrieval filters.
    companies = [symbol for symbol in companies if not (
        symbol.lower() in DEFAULT_COMPANIES and symbol not in DEFAULT_COMPANIES[symbol.lower()])]
    # Explicit lowercase symbols must replace old scope too, even if not in this corpus.
    company_patterns = (r'\b(?:cua|cong ty|co phieu|ma ck|ma)\s+([a-z]{3,5})\b',
                        r'\b([a-z]{3,5})\s+(?:nam|quy|thang)\s+(?:\d{4}|\d{1,2}[/ -]\d{4}|nay|truoc)\b')
    if (market_request or {}).get('query'):
        company_patterns = (r'\b(?:co phieu|ma ck|ma)\s+([a-z]{3})\b',)
    for pattern in company_patterns:
        companies += [token.upper() for token in re.findall(pattern, company_norm)
                      if token not in ticker_stop and token.upper() not in reserved]
    if market_request:
        for pattern in (r'\b(?:gia|tin tuc|news|su kien)\s+([a-z]{3})\b',
                        r'\b([a-z]{3})\s+(?:gia|hom nay|hien tai|moi nhat)\b'):
            companies += [token.upper() for token in re.findall(pattern, company_norm)
                          if token not in ticker_stop and token.upper() not in reserved]
    # Some valid exchange tickers are also ordinary Vietnamese words.  In a
    # causal phrase, "sao" belongs to "vì sao", not ticker SAO.
    if re.search(r'\bvi sao\b', norm):
        companies = [company for company in companies if company != 'SAO']
    if not companies and re.fullmatch(r'(?:con |khong,? la |la )?[a-z]{3}', company_norm):
        token = company_norm.split()[-1]
        if token not in ticker_stop | {'sau', 'nam', 'nay', 'cho', 'xem', 'moi'}:
            companies = [token.upper()]
    # Canonicalize after every extraction pass, including lowercase slot replies.
    companies = list(dict.fromkeys(DEFAULT_COMPANIES.get(symbol.lower(), (symbol,))[0]
        for symbol in companies if (symbol not in NON_COMPANY_CODES or symbol in explicit_tickers)
        and (symbol in registered or symbol.lower() not in language)))
    # Bond identifiers resolve only through a registered issuer prefix.
    companies.extend(s for s in re.findall(r'\b([A-Z]{3})\d{6,}\b', text)
                     if s in registered and s not in companies)
    # A headline's ticker prefix names the document owner. Other named
    # companies in that headline can be counterparties (e.g. CTG and VBI).
    owner = re.match(r'^([a-z]{3})\s*:', (market_request or {}).get('query') or '')
    if owner and owner[1].upper() in registered:
        companies = [owner[1].upper()]
    known = [symbol for symbol in companies if symbol in TICKERS]
    if (annual and len(known) == 1
            and re.search(r'\b(?:phu thuoc|doi tac|khach hang|hop tac)\b', norm)
            and not re.search(r'\b(?:so sanh|doi chieu|cua ca hai)\b', norm)):
        companies = known  # named counterparties are mentions, not extra report owners
    if companies:
        scope['companies'] = list(dict.fromkeys(companies))
        if (context or {}).get('companies') and scope['companies'] != context['companies']:
            scope.pop('_pending_publisher', None)
            scope.pop('_pending_reporting_entity', None)
    if annual:
        return finish(*annual_scope(text, norm, scope, context))
    if market_request:
        if ((context or {}).get('companies') and scope.get('companies')
                and market_request.get('query') and _company_reply(norm, scope['companies'])):
            market_request['query'] = _annual_company_question(market_request['query'], context, scope['companies'])
        scope = {key: value for key, value in scope.items() if key in ('companies', '_clarification_state')}
        decision['scope'] = scope
        source_type = {'QUOTE': 'PRICE', 'NEWS': 'NEWS', 'ANALYSIS': 'MARKET_ANALYSIS'}[
            market_request['kind']
        ]
        scope.update(source_type=source_type,
                     metric_code='LAST_PRICE' if market_request['kind'] in ('QUOTE', 'ANALYSIS') else None,
                     periods=[market_request['day'] or market_request.get('month')] if market_request['day'] or market_request.get('month') else [],
                     _market_request=market_request)
        if market_request.get('market_wide'):
            scope['companies'] = []
            scope['topic'] = 'MARKET_DAILY_DIGEST'
        calendar_issue = scope['_market_request'].pop('_calendar_issue', None)
        calendar_message = scope['_market_request'].pop('_calendar_message', '')
        if calendar_issue:
            return finish('ASK_CLARIFICATION', calendar_issue, calendar_message)
        if scope['_market_request'].pop('invalid_date', False):
            return finish('ASK_CLARIFICATION', 'INVALID_DATE', 'Ngày chưa hợp lệ. Bạn muốn xem ngày nào? Ví dụ: 22/10/2026.')
        publishers = [p for p in ('cafef', 'fireant') if re.search(r'\b'+p+r'\b', norm)]
        if len(publishers) > 1:
            scope['_pending_publisher'] = True
            return finish('ASK_CLARIFICATION', 'AMBIGUOUS_PUBLISHER', 'Bạn muốn xem nguồn CafeF hay FireAnt trước?')
        if publishers: scope['publisher'] = publishers[0]
        elif (context or {}).get('publisher'): scope['publisher'] = context['publisher']
        if market_request.get('market_wide'):
            return finish('MARKET_LOOKUP', 'CURRENT_MARKET_DIGEST',
                          'Đang tra cứu bản tin tổng hợp và tin nổi bật trong ngày.')
        if not scope.get('companies'):
            return finish('ASK_CLARIFICATION', 'MISSING_COMPANY', 'Mình tra cứu giá và tin tức của các công ty trong kho dữ liệu. Bạn muốn xem công ty nào?')
        if len(scope['companies']) > (10 if market_request.get('action') in ('DETAIL', 'SUMMARY') and market_request.get('query') else 1):
            return finish('ASK_CLARIFICATION', 'SCOPE_TOO_LARGE', 'Vui lòng chọn một mã cổ phiếu cho mỗi lần tra cứu giá hoặc tin mới.')
        return finish('MARKET_LOOKUP', 'CURRENT_MARKET_REQUEST', 'Đang tra cứu nguồn giá hoặc tin tức đang cập nhật.')
    if scope.pop('_market_request', None):
        for key in ('periods', 'metric_code', 'source_type', 'publisher', 'measure_basis', 'reporting_entity'):
            scope.pop(key, None)
    found = find_metrics(norm)
    # What the question says besides the metric names: a word that is part of a metric name ("cổ đông" in
    # "LNST thuộc cổ đông công ty mẹ", "sở hữu" in "vốn chủ sở hữu") says nothing about people or ownership.
    residual = without_metrics(norm)
    # Users often say "lợi nhuận ... sau thuế" without the exact phrase
    # "lợi nhuận sau thuế". Resolve that explicit tax basis in the same turn.
    profit_requested = ('loi nhuan' in norm or (bool(re.search(r'\b(?:lời|lãi)\b', text.lower()))
                        and not re.search(r'\b(?:lai suat|lai vay|lai tien gui|lai tiet kiem)\b', norm))
                        or bool(re.search(r'\b(?:loi|lai)\s+bao nhieu\b', norm)))
    if not found and profit_requested:
        if re.search(r'\bsau thue\b', norm): found = ['PROFIT_AFTER_TAX']
        elif re.search(r'\btruoc thue\b', norm): found = ['PROFIT_BEFORE_TAX']
    # Prefer the most specific named metric over a containing phrase (retained earnings vs PAT).
    if 'RETAINED_EARNINGS' in found and 'PROFIT_AFTER_TAX' in found:
        found.remove('PROFIT_AFTER_TAX')
    if 'PARENT_NET_PROFIT' in found and 'PROFIT_AFTER_TAX' in found:
        found.remove('PROFIT_AFTER_TAX')
    if 'NON_CURRENT_LIABILITIES' in found and 'CURRENT_LIABILITIES' in found:
        found.remove('CURRENT_LIABILITIES')
    multiple = len(found) > 1
    from .hybrid_router.intent_policy import PROFILE_TERMS, contains
    company_profile = company_overview_question(norm) or contains(norm, PROFILE_TERMS) or bool(re.search(r'\bthong tin\b', norm) and scope.get('companies'))
    comparison = bool(re.search(r'\b(?:so sanh|doi chieu|khac nhau|hon kem)\b', norm))
    overall_comparison = comparison and not found and not profit_requested
    relationship_lookup = bool(re.search(
        r'\b(?:chu tich|ceo|tong giam doc|giam doc|lanh dao|co dong|so huu|'
        r'hoi dong|hdqt|hdtv|ban dieu hanh|ban kiem soat|nhan su quan ly)\b', residual if found else norm
    ))
    # A statement row is the company-wide total. A metric restricted to a part of the business (a market,
    # a segment, a subsidiary) or asked "theo thuyết minh" is in the notes of the annual report, never in
    # that row, so it must not be answered with the total.
    part_of_business = bool(found and (re.search(
        r'\b(?:thi truong nuoc ngoai|nuoc ngoai|trong nuoc|noi dia|hai ngoai|xuat khau|phan khuc|'
        r'linh vuc|bo phan|cong ty con|cong ty thanh vien|theo (?:tung )?(?:khu vuc|thi truong|san pham|dich vu)|'
        r'thuyet minh)\b', residual)
        # "mảng" and "khối" lose their meaning without diacritics ("mang lại", "khởi sắc"), so read them as typed.
        or re.search(r'\b(?:mảng|khối)\s+\w+', text.lower())))
    if part_of_business and scope.get('companies'):
        return finish(*annual_scope(text, norm, scope, context))
    ambiguous_members = bool(re.search(r'\bthanh vien\b', norm)) or bool(scope.get('_pending_membership'))
    if ambiguous_members and not relationship_lookup and not found and not profit_requested:
        for key in ('_pending_metric', '_metric_candidates', '_pending_quarter', '_pending_ytd',
                    '_pending_reporting_entity', '_pending_publisher', 'measure_basis', 'publisher'):
            scope.pop(key, None)
        scope.update(source_type='NEWS', metric_code=None, periods=[], reporting_entity='UNKNOWN',
                     topic='MEMBERSHIP_SELECTION', _pending_membership=True)
        if not scope.get('companies'):
            return finish('ASK_CLARIFICATION', 'MISSING_COMPANY', 'Bạn muốn xem thành viên của công ty nào?')
        return finish('ASK_CLARIFICATION', 'AMBIGUOUS_COMPANY_MEMBERS',
                      'Bạn muốn xem thành viên hội đồng quản trị hay ban điều hành?')
    if relationship_lookup or found or profit_requested:
        scope.pop('_pending_membership', None)
    if (found or profit_requested) and scope.get('source_type') in ('NEWS', 'PRICE', 'MARKET_ANALYSIS'):
        # Publication/trading dates are not statement reporting periods.
        for key in ('periods', 'measure_basis', 'reporting_entity'):
            scope.pop(key, None)
    event_impact = bool(
        re.search(r'\b(?:bi bat|bat giu|khoi to|dieu tra|truy to|tam giam)\b', norm)
        and re.search(r'\b(?:co phieu|anh huong|tac dong|he qua)\b', norm)
    )
    if len(found) == 1 and (context or {}).get('metric_code') and found[0] != context['metric_code']:
        scope.pop('_pending_reporting_entity', None)
    publishers = [name for name in ('cafef', 'fireant') if re.search(r'\b'+name+r'\b', norm)]
    qualitative_document = bool(re.search(
        r'\b(?:chia se|phat bieu|noi gi|ke hoach|chien luoc|dinh huong|muc tieu|'
        r'cam ket|quan diem|co dong lon|danh sach co dong|chu tich|ceo|tong giam doc|'
        r'lanh dao|bi bat|bat giu|khoi to|dieu tra|truy to|tam giam)\b', norm
    ) or re.search(r'\bAI\b', text))
    news = bool(
        re.search(r'\b(?:tin tuc|tin|news)\b', norm)
        or qualitative_document
        or (relationship_lookup and not found and not profit_requested)
        or (scope.get('source_type') == 'NEWS' and publishers)
    )
    if event_impact:
        scope.update(companies=[], source_type='NEWS', metric_code=None,
                     topic='EVENT_IMPACT', reporting_entity='UNKNOWN')
        scope.pop('_pending_metric', None)
    elif company_profile and not overall_comparison:
        scope.update(source_type='COMPANY_PROFILE', metric_code=None, topic='COMPANY_PROFILE')
        scope['periods'] = []
        for key in list(scope):
            if key.startswith(('_pending_', '_person_', '_source_', '_hybrid_')):
                scope.pop(key, None)
        scope.pop('_pending_metric', None)
    elif overall_comparison:
        scope.update(source_type='COMPANY_OVERVIEW', metric_code=None, topic='OVERALL_COMPARISON')
        scope.pop('_pending_metric', None)
    elif news:
        scope.update(source_type='NEWS', metric_code=None, reporting_entity='UNKNOWN')
        if relationship_lookup:
            scope['topic'] = 'RELATIONSHIP_LOOKUP'
            for key in ('_pending_quarter', '_pending_ytd', '_pending_reporting_entity',
                        'measure_basis', '_metric_candidates'):
                scope.pop(key, None)
            # A new organizational question does not inherit an unrelated report period.
            scope.pop('periods', None)
        scope.pop('_pending_metric', None)
        if len(publishers) > 1:
            scope.pop('publisher', None)
            scope['_pending_publisher'] = True
        elif publishers:
            scope['publisher'] = publishers[0]
            scope.pop('_pending_publisher', None)
    elif multiple:
        scope.update(source_type='BCTC', metric_code=None, _pending_metric='MULTIPLE', _metric_candidates=found)
    elif found:
        scope.update(source_type='BCTC', metric_code=found[0])
        scope.pop('_pending_metric', None)
        scope.pop('_metric_candidates', None)
    elif profit_requested:
        scope.update(source_type='BCTC', metric_code=None, _pending_metric='PROFIT')
    elif scope.get('_pending_metric') == 'PROFIT' and norm in ('sau', 'sau thue', 'truoc', 'truoc thue'):
        scope.update(metric_code='PROFIT_AFTER_TAX' if norm.startswith('sau') else 'PROFIT_BEFORE_TAX')
        scope.pop('_pending_metric', None)
    elif metric_group(norm):
        scope.update(source_type='BCTC', metric_code=None, _pending_metric=metric_group(norm))
        scope.pop('_metric_candidates', None)
    elif re.search(r'\b(?:chi tieu|roe|roa|pe|pb)\b', norm) and not (scope.get('metric_code') and _keep_metric(norm)):
        scope.update(source_type='BCTC', metric_code=None, _pending_metric='GENERIC')
    elif (not found and not profit_requested and scope.get('metric_code')
          and _is_open_question(norm, scope) and not _keep_metric(norm)
          and not re.search(r'\b(?:hop nhat|bao cao rieng|rieng le|giu nguyen|cung ky)\b', norm)):
        scope.pop('metric_code', None)
        scope.pop('source_type', None)
        scope.pop('measure_basis', None)
    if scope.get('source_type') != 'NEWS':
        scope.pop('publisher', None)
        scope.pop('_pending_publisher', None)
    consolidated = 'hop nhat' in norm
    # "công ty mẹ" inside the metric name "LNST thuộc cổ đông công ty mẹ" is not a request for the parent-only report.
    parent = ('bao cao rieng' in norm or re.search(r'\brieng le\b', norm)
              or bool(re.search(r'\bcong ty me\b', residual if found else norm))
              or (scope.get('_pending_reporting_entity') and norm in ('rieng', 'rieng le')))
    if consolidated and parent:
        scope.update(reporting_entity='UNKNOWN', _pending_reporting_entity=True)
    elif consolidated:
        scope['reporting_entity'] = 'CONSOLIDATED'
        scope.pop('_pending_reporting_entity', None)
    elif parent:
        scope['reporting_entity'] = 'PARENT'
        scope.pop('_pending_reporting_entity', None)
    scope.setdefault('reporting_entity', 'UNKNOWN')
    metric = scope.get('metric_code')
    previous = context or {}
    if ((previous.get('companies') and scope.get('companies') != previous['companies'])
            or (previous.get('metric_code') and metric != previous['metric_code'])):
        scope.pop('_pending_quarter', None)
        scope.pop('_pending_ytd', None)
    month = re.search(r'\bthang\s+(\d{1,2})[/ -]((?:19|20|21)\d{2})\b', norm)
    period, error = _live_period(norm, metric, scope)
    if error:
        scope.pop('periods', None)
        return finish('ASK_CLARIFICATION', error, 'Ngày hoặc kỳ chưa hợp lệ hoặc có nhiều kỳ. Bạn muốn xem quý, năm nào?')
    if month and scope.get('source_type') == 'NEWS':
        if not 1 <= int(month[1]) <= 12:
            return finish('ASK_CLARIFICATION', 'INVALID_DATE', 'Tháng chưa hợp lệ.')
        scope['periods'] = [f'{month[2]}-{int(month[1]):02}']
    elif period:
        if period['granularity'] == 'YEAR':
            scope['periods'] = [str(period['year'])]
        elif period['granularity'] == 'QUARTER' or (period['granularity'] == 'DAY' and metric in POINT_METRICS):
            end = date.fromisoformat(period['end'])
            if end.month % 3 or end.day != calendar.monthrange(end.year, end.month)[1]:
                return finish('ASK_CLARIFICATION', 'UNSUPPORTED_PERIOD', 'Báo cáo tài chính cần kỳ năm hoặc ngày cuối quý cụ thể.')
            scope['periods'] = [f'{end.year}-Q{end.month//3}']
        elif scope.get('source_type') == 'NEWS' and period['granularity'] == 'DAY':
            scope['periods'] = [period['end']]
        else:
            return finish('ASK_CLARIFICATION', 'UNSUPPORTED_PERIOD', 'Bạn muốn xem riêng quý hay cả năm nào? Chưa hỗ trợ tự ghép các kỳ.')
        scope['measure_basis'] = period['measure_basis']
    if metric in POINT_METRICS: scope['measure_basis'] = 'POINT_IN_TIME'
    elif metric and scope.get('measure_basis') == 'POINT_IN_TIME' and scope.get('periods'):
        scope['measure_basis'] = 'STANDALONE_QUARTER' if '-Q' in scope['periods'][0] else 'FULL_YEAR'
    if not scope.get('companies') and scope.get('topic') != 'EVENT_IMPACT':
        if metric or scope.get('topic'):
            return finish('ASK_CLARIFICATION', 'MISSING_COMPANY', 'Bạn muốn xem công ty nào?')
        return finish('ASK_CLARIFICATION', 'MISSING_COMPANY',
                      'Mình tra cứu báo cáo, chỉ tiêu tài chính, giá và tin tức của các công ty trong kho dữ liệu. '
                      'Bạn muốn xem công ty nào? Ví dụ: "Doanh thu thuần quý 2/2026 của FPT".')
    if scope.get('_pending_publisher'):
        return finish('ASK_CLARIFICATION', 'AMBIGUOUS_PUBLISHER', 'Bạn muốn xem nguồn CafeF hay FireAnt trước?')
    if scope.get('_pending_reporting_entity'):
        return finish('ASK_CLARIFICATION', 'AMBIGUOUS_REPORTING_ENTITY', 'Bạn muốn xem báo cáo hợp nhất hay báo cáo riêng?')
    if not metric and scope.get('source_type') not in ('NEWS', 'COMPANY_PROFILE', 'COMPANY_OVERVIEW'):
        if (not multiple and not scope.get('source_type') and not scope.get('_pending_metric')
                and _is_open_question(norm, scope)):
            # A full question about a company that names no statement metric ("tỷ lệ nhân sự nữ", "đơn vị
            # kiểm toán là ai") is a question for its annual report; asking "which metric?" cannot help.
            return finish(*annual_scope(text, norm, scope, context))
        return finish('ASK_CLARIFICATION', 'MULTIPLE_METRICS' if multiple else 'MISSING_METRIC', 'Bạn muốn xem chỉ tiêu nào?')
    if not scope.get('periods'):
        if scope.get('topic') in ('RELATIONSHIP_LOOKUP', 'EVENT_IMPACT'):
            scope['periods'] = ['LATEST_AVAILABLE_PERIOD']
            return finish('SEARCH', 'SCOPE_READY', 'Đang tìm nguồn về quan hệ doanh nghiệp và sự kiện liên quan.')
        if scope.get('source_type') == 'COMPANY_PROFILE':
            return finish('SEARCH', 'SCOPE_READY', 'Đang tìm hồ sơ doanh nghiệp trong corpus đã chọn.')
        if scope.get('source_type') == 'COMPANY_OVERVIEW':
            scope['periods'] = [str(today.year)]
            return finish('SEARCH', 'SCOPE_READY', 'Đang tìm dữ liệu để so sánh tổng quan.')
        if scope.get('_pending_quarter'):
            return finish('ASK_CLARIFICATION', 'MISSING_YEAR', f"Bạn muốn xem quý {scope['_pending_quarter']} của năm nào?")
        scope['periods'] = ['LATEST_AVAILABLE_PERIOD']
        return finish('SEARCH', 'LATEST_PERIOD_DEFAULTED', 'Không có thời gian cụ thể; đang dùng kỳ mới nhất có trong nguồn.')
    if len(scope['companies']) > 2 or len(scope['periods']) > 2:
        return finish('ASK_CLARIFICATION', 'SCOPE_TOO_LARGE', 'Vui lòng hỏi tối đa hai mã và hai kỳ mỗi lần.')
    return finish('SEARCH', 'SCOPE_READY', 'Đang tìm bằng chứng trong corpus đã chọn.')


class DenseEvidenceRetriever:
    """Corpus-bound adapter with dense or independently indexed BM25/RRF retrieval."""
    def __init__(self, pool, embedder, *, corpus_version_id=V4_CORPUS, model_ref=MODEL,
                 backend='dense', cache_dir=None, corpus_resolver=None, vector_only=False):
        if backend not in ('dense', 'hybrid'):
            raise ValueError('Unsupported retrieval backend')
        if vector_only and backend != 'dense':
            raise ValueError('Vector-only evaluation requires dense retrieval')
        self.pool, self.embedder = pool, embedder
        self.corpus_version_id = str(uuid.UUID(corpus_version_id))
        self.model_ref = model_ref
        self.backend = backend
        self.vector_only = vector_only
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path(__file__).resolve().parents[1] / 'vector_retrieval' / '.cache'
        self._hybrid = None
        self._cache_lock = asyncio.Lock()
        self._annual_catalogue_lock = asyncio.Lock()
        self._annual_catalogue = None
        self._embedding_init_task = None
        self.corpus_resolver = corpus_resolver
        # The serving pointer and corpus status are read over several network round trips
        # (measured 0.5-5 s per call). Reuse a verified FROZEN/ACTIVE result briefly; a newly
        # published corpus is picked up within this many seconds. Never caches a failure.
        self.corpus_cache_seconds = 120 if corpus_resolver is not None else 0
        self._corpus_cache = None
        self._embed_cache = OrderedDict()
        self._embed_cache_lock = threading.Lock()
        self._embed_cache_maxsize = 256
        self._retrieve_concurrency = 4

    def _embed_query_cached(self, text):
        cache = getattr(self, '_embed_cache', None)
        lock = getattr(self, '_embed_cache_lock', None)
        key = (getattr(self.embedder, 'model_name', None), getattr(self.embedder, 'revision', None), text)
        if cache is not None and lock is not None:
            with lock:
                cached = cache.get(key)
                if cached is not None:
                    cache.move_to_end(key)
                    return list(cached)
        with _embedding_lock:
            vector = self.embedder.embed_query(text)
        if cache is not None and lock is not None and isinstance(vector, (list, tuple)) and vector:
            with lock:
                cache[key] = tuple(vector)
                cache.move_to_end(key)
                maxsize = getattr(self, '_embed_cache_maxsize', 256)
                while len(cache) > maxsize:
                    cache.popitem(last=False)
        return list(vector) if isinstance(vector, tuple) else vector

    def _hybrid_instance(self):
        from ..vector_retrieval.backend import HybridRetriever
        if self._hybrid is None:
            delegate = self.embedder
            retriever = self
            class LockedEmbedder:
                model_name = delegate.model_name
                revision = delegate.revision
                def embed_query(self, text):
                    return retriever._embed_query_cached(text)
            # Frozen corpora are immutable. Membership/model fingerprints and
            # returned source hashes are still checked on every search.
            self._hybrid = HybridRetriever(self.pool, LockedEmbedder(), corpus_version_id=self.corpus_version_id,
                                           max_cache_age=7*24*3600)
        return self._hybrid

    async def _corpus(self):
        import time as _time
        from ..documents.shared_serving import shared_pointer
        # The shared serving pointer (refreshed in memory from PostgreSQL every ~15 s, no I/O here) is part
        # of the key: a publish from any machine drops the cache. Without a known pointer the short TTL applies.
        pointer = shared_pointer().get()
        pointer = (pointer['corpus_id'], pointer['index_id']) if pointer else None
        ttl = getattr(self, 'corpus_cache_seconds', 0)
        if pointer is None:
            ttl = min(ttl, 15)
        cached = getattr(self, '_corpus_cache', None)
        if (cached is not None and cached[1] == self.corpus_version_id and cached[3:4] == (pointer,)
                and _time.monotonic() - cached[0] < ttl):
            return dict(cached[2])
        corpus = await self._corpus_uncached()
        self._corpus_cache = (_time.monotonic(), self.corpus_version_id, dict(corpus), pointer)
        return corpus

    async def _corpus_uncached(self):
        if self.corpus_resolver is not None:
            current = str(uuid.UUID(await asyncio.to_thread(self.corpus_resolver)))
            if current != self.corpus_version_id:
                self.corpus_version_id = current
                self._hybrid = None
        corpus = await repository.get_corpus_index(self.pool, self.corpus_version_id)
        if (not corpus or corpus['corpus_status'] != 'FROZEN' or corpus['index_status'] != 'ACTIVE'
                or corpus['embedding_model'] != self.model_ref):
            raise ReconstructionError('CORPUS_NOT_READY', 'Pinned corpus or model is not ready')
        return corpus

    async def corpus_companies(self):
        """Symbols with a financial statement or annual report in the serving corpus (cached per corpus)."""
        await self._corpus()
        cached = getattr(self, '_corpus_companies', None)
        if cached is None or cached[0] != self.corpus_version_id:
            async with self.pool.acquire() as conn:
                rows = await conn.fetch(
                    '''SELECT DISTINCT c.symbol FROM public.corpus_documents cd
                       JOIN public.documents d USING(document_id) JOIN public.companies c USING(company_id)
                       WHERE cd.corpus_version_id=$1::uuid AND d.doc_type IN ('FINANCIAL_STATEMENT','ANNUAL_REPORT')''',
                    uuid.UUID(self.corpus_version_id))
            cached = self._corpus_companies = (self.corpus_version_id, sorted(row['symbol'] for row in rows))
        return cached[1]

    async def annual_report_years(self,companies):
        """Read report membership without embedding or generating an answer."""
        corpus=await self._corpus()
        cid,iid=str(self.corpus_version_id),str(corpus['index_version_id'])
        key=(cid,iid)
        async with self._annual_catalogue_lock:
            cached=self._annual_catalogue
            if cached is None or cached[0]!=key:
                async with self.pool.acquire() as conn:
                    async with conn.transaction(readonly=True):
                        rows=await conn.fetch('''SELECT DISTINCT
                            coalesce(c.symbol,t.locator_json->>'symbol') AS symbol,
                            t.locator_json->>'reporting_year' AS year
                            FROM public.corpus_documents cd
                            JOIN public.documents d ON d.document_id=cd.document_id AND cd.document_hash=d.sha256
                            JOIN public.text_chunks t ON t.document_id=d.document_id AND t.index_version_id=$2::uuid
                            LEFT JOIN public.companies c ON c.company_id=d.company_id
                            WHERE cd.corpus_version_id=$1::uuid AND d.doc_type='ANNUAL_REPORT'
                              AND t.superseded_at IS NULL
                              AND t.locator_json->>'reporting_year' ~ '^(19|20|21)[0-9]{2}$' ''',
                            uuid.UUID(cid),uuid.UUID(iid),timeout=3.5)
                years={}
                for row in rows:
                    if row['symbol']:years.setdefault(row['symbol'],[]).append(row['year'])
                cached=self._annual_catalogue=(key,years)
        return {'corpus_version_id':cid,'index_version_id':iid,
                'years_by_company':{company:sorted(cached[1].get(company,[])) for company in companies}}

    async def _ensure_embedding_ready(self, *, wait=False):
        # Lightweight test/custom embedders need no separate initialization.
        embedder = getattr(self, 'embedder', None)
        prepare = getattr(embedder, 'prepare', None)
        if prepare is None or getattr(embedder, 'is_ready', True):
            return
        task = self._embedding_init_task
        if task is None:
            task = self._embedding_init_task = asyncio.create_task(asyncio.to_thread(prepare))
            # Keep initialization alive if a user request ends; observe failures
            # without logging paths, credentials, or model source configuration.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        try:
            if wait:
                await asyncio.shield(task)
            else:
                await asyncio.wait_for(asyncio.shield(task), .1)
        except TimeoutError as exc:
            raise ReconstructionError('EMBEDDING_WARMING', 'Embedding initialization in progress') from exc
        except Exception as exc:
            self._embedding_init_task = None
            raise ReconstructionError('EMBEDDING_INIT_FAILED', 'Embedding initialization failed') from exc

    @stage('embed')
    async def _embed(self, question):
        await self._ensure_embedding_ready()
        vector = await asyncio.to_thread(self._embed_query_cached, question)
        if (len(vector) != 1024 or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)
                or not any(vector)):
            raise ReconstructionError('INVALID_QUERY_VECTOR', 'Invalid embedding')
        return vector

    async def warmup(self):
        """Warm the same model/BM25 objects used by chat, without Gemini or history."""
        corpus = await self._corpus()
        await self._ensure_embedding_ready(wait=True)
        await self._embed('Khởi tạo bộ tìm kiếm tài chính')
        if self.backend == 'hybrid':
            async with self._cache_lock:
                await self._hybrid_instance().prepare_cache(
                    corpus['index_version_id'], self.cache_dir / ('corpus-' + self.corpus_version_id + '.json'))
        return {'backend': self.backend, 'index_version_id': corpus['index_version_id']}

    async def _hybrid_rows(self, question, scope, corpus, company, period, doc_type=None):
        from ..vector_retrieval.backend import RetrievalError
        await self._ensure_embedding_ready()
        self._hybrid_instance()
        cache = self.cache_dir / ('corpus-' + self.corpus_version_id + '.json')
        doc_type = doc_type or ('ANNUAL_REPORT' if scope['source_type'] == 'BCTN' else
                               'NEWS' if scope['source_type'] == 'NEWS' else 'FINANCIAL_STATEMENT')
        params = dict(company=company, period=period,
                      doc_type=doc_type,
                      publisher=scope.get('publisher'),
                      published_date=period if doc_type == 'NEWS' and period and len(period) == 10 else None,
                      exact_period=doc_type in ('FINANCIAL_STATEMENT', 'ANNUAL_REPORT') and period is not None,
                      top_k=20, candidates=100)
        rebuildable = ('CACHE_BUILD_REQUIRED', 'CACHE_EXPIRED', 'CACHE_STALE', 'CACHE_VERSION_MISMATCH')
        try:
            result = await self._hybrid.search(question, corpus['index_version_id'], cache, **params)
        except RetrievalError as exc:
            if exc.code not in rebuildable: raise
            # A request must not rebuild the entire corpus BM25 cache. Use the
            # existing scoped dense reader; source reconstruction and hashes are
            # still checked below. Startup warmup prepares hybrid separately.
            vector = await self._embed(question)
            rows = await repository.vector_search_filtered(
                self.pool, corpus['index_version_id'], vector, 20,
                company_symbol=company, period=period, doc_type=doc_type,
                corpus_version_id=self.corpus_version_id,
                exact_period=params['exact_period'])
            return [dict(row, score_type='COSINE_SIMILARITY') for row in rows]
        return [dict(chunk_id=item['chunk_id'], document_id=item['document_id'],
                     text=item['text'], content_hash=item['content_hash'],
                     source_sha256=item['source_sha256'], title=item['title'],
                     locator_json=item['locator'], score=item['rrf_score']) for item in result['results']]

    async def _financial_latest_period(self, company, corpus):
        # Resolve the default period before top-k retrieval; otherwise older
        # periods can crowd the requested metric out of the candidate window.
        async with self.pool.acquire() as conn:
            return await conn.fetchval('''SELECT coalesce(p.period_code,t.locator_json->>'period_code') AS period
                FROM text_chunks t JOIN documents d USING(document_id)
                JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
                LEFT JOIN companies c USING(company_id)
                LEFT JOIN reporting_periods p USING(period_id)
                WHERE cd.corpus_version_id=$1::uuid AND t.index_version_id=$2::uuid
                  AND t.superseded_at IS NULL AND d.doc_type='FINANCIAL_STATEMENT'
                  AND coalesce(c.symbol,t.locator_json->>'symbol')=$3
                  AND coalesce(p.period_code,t.locator_json->>'period_code') ~ '^[0-9]{4}-(Q[1-4]|YEAR)$'
                ORDER BY left(coalesce(p.period_code,t.locator_json->>'period_code'),4) DESC,
                  CASE WHEN coalesce(p.period_code,t.locator_json->>'period_code') LIKE '%-YEAR' THEN 5
                       ELSE right(coalesce(p.period_code,t.locator_json->>'period_code'),1)::int END DESC
                LIMIT 1''',uuid.UUID(self.corpus_version_id),uuid.UUID(str(corpus['index_version_id'])),company)

    async def _annual_latest_year(self, company, corpus):
        async with self.pool.acquire() as conn:
            async with conn.transaction(readonly=True, isolation='repeatable_read'):
                return await conn.fetchval('''SELECT max(t.locator_json->>'reporting_year')
                    FROM text_chunks t JOIN documents d USING(document_id)
                    JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
                    LEFT JOIN companies c USING(company_id)
                    WHERE cd.corpus_version_id=$1::uuid AND t.index_version_id=$2::uuid
                      AND t.superseded_at IS NULL AND d.doc_type='ANNUAL_REPORT'
                      AND coalesce(c.symbol,t.locator_json->>'symbol')=$3
                      AND t.locator_json->>'reporting_year' ~ '^(19|20|21)[0-9]{2}$' ''',
                    uuid.UUID(str(self.corpus_version_id)), uuid.UUID(str(corpus['index_version_id'])), company)

    async def _annual_rows(self, rows, corpus, company, year):
        from ..documents.annual_source_reader import read_annual_chunk
        from ..documents.shared_source import read_release_root
        verified, cache = [], {}
        async with self.pool.acquire() as conn:
            async with conn.transaction(readonly=True, isolation='repeatable_read'):
                for row in rows[:5]:
                    source = await read_annual_chunk(conn, row['chunk_id'], self.corpus_version_id, cache)
                    loc = source['locator']
                    actual_year = str(loc.get('reporting_year', ''))
                    if (source['index_version_id'] != str(corpus['index_version_id'])
                            or loc.get('symbol') != company or actual_year != year):
                        raise ReconstructionError('ANNUAL_SCOPE_MISMATCH', 'Annual source differs from requested company/report year')
                    root = await read_release_root(conn, source['index_version_id'], cache)
                    member = next((m for m in root['sources'] if m['source_table'] == loc['source_table']
                                   and m['source_id'] == loc['source_id']), None)
                    if member is None:
                        raise ReconstructionError('SOURCE_MISSING', 'Annual source absent from release')
                    verified.append({**row, 'text': source['chunk_text'], 'document_id': source['document_id'],
                        'content_hash': source['content_hash'], 'source_sha256': member['sha256'],
                        'locator_json': loc, 'title': source['title'], 'source_url': source['source_url'],
                        'source_verified': True})
        return verified

    async def _annual_lexical_rows(self, question, corpus, company, year):
        key=(str(self.corpus_version_id),str(corpus['index_version_id']),company,year)
        locks=getattr(self,'_annual_lexical_locks',None)
        if locks is None: locks=self._annual_lexical_locks={}
        lock=locks.setdefault(key,asyncio.Lock())
        async with lock:
            return await self._annual_lexical_rows_locked(question,corpus,company,year)

    async def _news_lexical_rows(self, question, corpus, company, period, *, source_url=None):
        key=('NEWS',str(self.corpus_version_id),str(corpus['index_version_id']),company,period,source_url)
        locks=getattr(self,'_annual_lexical_locks',None)
        if locks is None:locks=self._annual_lexical_locks={}
        async with locks.setdefault(key,asyncio.Lock()):
            return await self._annual_lexical_rows_locked(question,corpus,company,period,doc_type='NEWS',source_url=source_url)

    async def _scoped_lexical_rows(self, question, corpus, company, period, doc_type):
        key=(doc_type,str(self.corpus_version_id),str(corpus['index_version_id']),company,period)
        locks=getattr(self,'_annual_lexical_locks',None)
        if locks is None:locks=self._annual_lexical_locks={}
        async with locks.setdefault(key,asyncio.Lock()):
            return await self._annual_lexical_rows_locked(question,corpus,company,period,doc_type=doc_type)

    async def _annual_lexical_rows_locked(self, question, corpus, company, year, *, doc_type='ANNUAL_REPORT',source_url=None):
        """Bounded report-local BM25 when dense recall misses an explicit term.

        Uses the same frozen membership and annual replay contract; no new
        chunking, embeddings, database writes or global cache rebuild.
        """
        from ..documents.shared_source import resolve_shared_source
        from ..vector_retrieval.ranking import BM25Index, tokenize
        key=(doc_type,str(self.corpus_version_id),str(corpus['index_version_id']),company,year,source_url)
        indexes=getattr(self,'_annual_lexical_indexes',None)
        if indexes is None: indexes=self._annual_lexical_indexes={}
        if key not in indexes:
            async with self.pool.acquire() as conn:
                async with conn.transaction(readonly=True,isolation='repeatable_read'):
                    rows=await conn.fetch('''SELECT t.chunk_id::text,t.document_id::text,t.index_version_id::text,
                        t.content_hash,t.page_number,t.locator_json,d.source_url,d.title
                        FROM text_chunks t JOIN documents d USING(document_id)
                        JOIN index_versions i USING(index_version_id)
                        JOIN corpus_versions cv USING(index_version_id)
                        JOIN corpus_documents cd ON cd.corpus_version_id=cv.corpus_version_id
                          AND cd.document_id=d.document_id AND cd.document_hash=d.sha256
                        LEFT JOIN companies c USING(company_id)
                        WHERE cv.corpus_version_id=$1::uuid AND t.index_version_id=$2::uuid
                          AND cv.status='FROZEN' AND i.status='ACTIVE' AND t.superseded_at IS NULL
                          AND d.doc_type=$5 AND (coalesce(c.symbol,t.locator_json->>'symbol')=$3
                            OR ($5='NEWS' AND EXISTS(SELECT 1 FROM news_articles n
                              WHERE n.article_id::text=t.locator_json->>'source_id' AND $3=ANY(n.symbols))))
                          AND ($6::text IS NULL OR coalesce(t.locator_json->>'url',d.source_url)=$6)
                          AND (($5='ANNUAL_REPORT' AND t.locator_json->>'reporting_year'=$4)
                            OR ($5='NEWS' AND ($4::text IS NULL OR coalesce(t.locator_json->>'published_at',
                              t.locator_json->'admin_news_snapshot'->>'published_at') LIKE $4||'%'))
                            OR ($5='COMPANY_PROFILE' AND $4::text IS NULL)
                            OR ($5='FINANCIAL_STATEMENT' AND (t.locator_json->>'period_code'=$4
                              OR ($4 ~ '^[0-9]{4}$' AND t.locator_json->>'period_code'=$4||'-YEAR'))))
                        ORDER BY t.chunk_index LIMIT 2001''',
                        uuid.UUID(str(self.corpus_version_id)),uuid.UUID(str(corpus['index_version_id'])),company,year,doc_type,source_url)
                    if len(rows)>2000: return []  # retain the existing scoped retrieval for oversized reports
                    tokens, members, bodies, cache={}, {}, {}, {}
                    if doc_type!='ANNUAL_REPORT':
                        from ..graph_review.sources import PostgresSourceReader
                        from ..documents.source_prefetch import prefetch_source_rows
                        news_reader=PostgresSourceReader(conn)
                        # Two bulk reads instead of one database round trip per chunk; every chunk is still verified.
                        await news_reader.prefetch([row['chunk_id'] for row in rows],str(self.corpus_version_id))
                        await prefetch_source_rows(conn,rows,news_reader.cache)
                    for raw in rows:
                        row=dict(raw)
                        loc=row['locator_json']
                        if isinstance(loc,str):loc=json.loads(loc)
                        # Tokenization is ranking only. Replay the pinned text
                        # and hash here; selected hits still pass the complete
                        # annual document/parent-lineage checks in _annual_rows.
                        if doc_type!='ANNUAL_REPORT':
                            source=await news_reader.read_current(row['chunk_id'],str(self.corpus_version_id))
                            if (not source.active or source.index_version_id!=row['index_version_id']
                                    or source.document_id!=row['document_id']
                                    or source.content_hash.strip()!=row['content_hash'].strip()):
                                raise ReconstructionError('NEWS_LEXICAL_BINDING_CHANGED' if doc_type=='NEWS' else 'SCOPED_LEXICAL_BINDING_CHANGED',
                                    'News ranking source binding changed' if doc_type=='NEWS' else 'Ranking source binding changed')
                            text=source.text
                            row.update(text=text,source_sha256=source.source_sha256,
                                locator_json=source.locator,source_verified=True)
                        else:
                            text=await resolve_shared_source(conn,row['index_version_id'],loc,row['content_hash'],cache)
                        body=tokenize(text.partition('\n')[2])
                        tokens[row['chunk_id']]=body
                        bodies[row['chunk_id']]=' '+' '.join(body)+' '
                        members[row['chunk_id']]=row
            if len(indexes)>=8: indexes.pop(next(iter(indexes)))
            indexes[key]=(BM25Index(tokens),members,bodies)
        index,members,bodies=indexes[key]
        stop=set('ai la co khong theo trong nam bao nhieu nao gi cua cho toi minh hay'.split())
        focus=[word for word in tokenize(question) if word not in stop]
        phrases=[' '+' '.join(focus[i:i+3])+' ' for i in range(len(focus)-2)]
        ranked=index.search(question,limit=2000)
        hits={cid for cid,_ in ranked if any(phrase in bodies[cid] for phrase in phrases)}
        ranked.sort(key=lambda pair:pair[0] not in hits)
        return [dict(members[cid],score=score,score_type='BM25',_phrase_match=cid in hits)
                for cid,score in ranked[:20]]

    @stage('retrieval', 'vector')
    async def retrieve(self, question, scope):
        if scope.get('source_type') == 'CONTENT':
            from .retrieval_recovery import recover_content
            return await recover_content(self.retrieve, question, scope)
        corpus = await self._corpus()
        search_question=question
        if scope.get('source_type') == 'BCTN':
            # Company/year are enforced by metadata. Repeating a brand alias
            # (CTIN appears on every resolution) must not swamp the actual
            # subject such as subsidiaries in semantic/BM25 ranking.
            from .hybrid_router.decision_engine import DEFAULT_COMPANIES
            aliases=[alias for alias,targets in DEFAULT_COMPANIES.items()
                     if ' ' not in alias and any(s in scope.get('companies',[]) for s in targets)]
            content=_fold(question)
            for alias in sorted(aliases,key=len,reverse=True):
                content=re.sub(r'\b'+re.escape(alias)+r'\b',' ',content)
            content=re.sub(r'\b(?:bao cao thuong nien|bctn|theo bao cao|theo|nam|(?:19|20|21)\d{2})\b',' ',content)
            search_question=' '.join(content.split()) or question
        vector = await self._embed(search_question) if self.backend == 'dense' else None
        items, seen = [], set()
        recovery_trace=[]
        recovery_deadline=None
        source_type = scope['source_type']
        doc_type = (
            'COMPANY_PROFILE'
            if source_type in ('COMPANY_PROFILE', 'COMPANY_OVERVIEW')
            else 'ANNUAL_REPORT' if source_type == 'BCTN'
            else 'NEWS' if source_type == 'NEWS' else 'FINANCIAL_STATEMENT'
        )
        companies = scope['companies'] or ([None] if scope.get('topic') == 'EVENT_IMPACT' else [])
        periods = [None] if doc_type == 'COMPANY_PROFILE' else scope['periods']
        pairs = [(company, period) for company in companies for period in periods]
        recovery_state = {'deadline': None}
        sem = asyncio.Semaphore(max(1, getattr(self, '_retrieve_concurrency', 4)))

        async def _fetch_pair(company, period):
            async with sem:
                pair_trace = []
                latest_period = period == 'LATEST_AVAILABLE_PERIOD'
                lookup_period = None if latest_period else period
                if doc_type == 'FINANCIAL_STATEMENT' and latest_period:
                    lookup_period = await self._financial_latest_period(company, corpus)
                    if not lookup_period:
                        return None, pair_trace
                if doc_type == 'ANNUAL_REPORT' and latest_period:
                    lookup_period = await self._annual_latest_year(company, corpus)
                    if not lookup_period:
                        return None, pair_trace
                if self.backend == 'hybrid':
                    rows = await self._hybrid_rows(search_question, scope, corpus, company, lookup_period, doc_type)
                else:
                    rows = await repository.vector_search_filtered(
                        self.pool, corpus['index_version_id'], vector, 20,
                        company_symbol=company, period=lookup_period,
                        doc_type=doc_type,
                        corpus_version_id=self.corpus_version_id,
                        exact_period=doc_type in ('FINANCIAL_STATEMENT', 'ANNUAL_REPORT') and lookup_period is not None,
                    )
                if doc_type == 'ANNUAL_REPORT':
                    from ..vector_retrieval.ranking import rrf
                    lexical = []
                    if not getattr(self, 'vector_only', False):
                        lexical = await self._annual_lexical_rows(search_question, corpus, company, lookup_period)
                        pair_trace.append(dict(source='BCTN', method='SCOPED_BM25', company=company, period=lookup_period, items=len(lexical)))
                    if lexical:
                        members = {row['chunk_id']: dict(row) for row in [*rows, *lexical]}
                        ranked = rrf([(row['chunk_id'], float(row['score'])) for row in rows],
                                     [(row['chunk_id'], float(row['score'])) for row in lexical], limit=20)
                        rows = [dict(members[r['chunk_id']], score=r['rrf_score'], score_type='RRF') for r in ranked]
                        rows.sort(key=lambda row: not row.get('_phrase_match', False))
                    rows = await self._annual_rows(rows, corpus, company, lookup_period)
                elif doc_type == 'NEWS' and not getattr(self, 'vector_only', False):
                    from ..vector_retrieval.ranking import rrf
                    if scope.get('_admin_source_url'):
                        lexical = await self._news_lexical_rows(search_question, corpus, company, lookup_period,
                                                                source_url=scope['_admin_source_url'])
                    else:
                        lexical = await self._news_lexical_rows(search_question, corpus, company, lookup_period)
                    pair_trace.append(dict(source='NEWS', method='SCOPED_BM25', company=company, period=lookup_period, items=len(lexical)))
                    if lexical:
                        members = {row['chunk_id']: dict(row) for row in [*rows, *lexical]}
                        ranked = rrf([(row['chunk_id'], float(row['score'])) for row in rows],
                                     [(row['chunk_id'], float(row['score'])) for row in lexical], limit=20)
                        rows = [dict(members[r['chunk_id']], score=r['rrf_score'], score_type='RRF') for r in ranked]
                elif doc_type in ('FINANCIAL_STATEMENT', 'COMPANY_PROFILE') and not getattr(self, 'vector_only', False):
                    # A failed top-k window is not evidence of missing data.
                    # Try one independent, bounded lexical search of the same
                    # frozen company/period/source before composing an answer.
                    metric = scope.get('metric_code')
                    usable = [r for r in rows if (not metric or '(' + metric + ')' in r.get('text', ''))
                              and (doc_type != 'FINANCIAL_STATEMENT' or reporting_entity_matches(
                                  r.get('text', '').split('\n', 1)[0], scope.get('reporting_entity', 'UNKNOWN')))]
                    if doc_type == 'FINANCIAL_STATEMENT' and scope.get('measure_basis') in ('YTD', 'STANDALONE_QUARTER'):
                        ytd = scope['measure_basis'] == 'YTD'
                        usable = [row for row in usable if bool(re.search(r'\b(?:luy ke|ytd)\b',
                                  _fold(row.get('text', '').split('\n', 1)[0]))) == ytd]
                    if not usable:
                        if recovery_state['deadline'] is None:
                            recovery_state['deadline'] = asyncio.get_running_loop().time() + 20
                        remaining = recovery_state['deadline'] - asyncio.get_running_loop().time()
                        attempt = dict(source=source_type, method='SCOPED_BM25', company=company, period=lookup_period)
                        try:
                            if remaining <= 0:
                                raise TimeoutError
                            recovered = await asyncio.wait_for(self._scoped_lexical_rows(
                                search_question, corpus, company, lookup_period, doc_type), remaining)
                            attempt.update(status='COMPLETE', items=len(recovered))
                        except TimeoutError:
                            recovered = []
                            attempt.update(status='TIMEOUT', items=0)
                        recovered = [dict(row, score=1 / (61 + rank), score_type='RRF')
                                     for rank, row in enumerate(recovered)]
                        pair_trace.append(attempt)
                        rows = list({r['chunk_id']: r for r in [*rows, *recovered]}.values())
                return rows, pair_trace

        if len(pairs) > 1:
            pair_results = await asyncio.gather(*(_fetch_pair(company, period) for company, period in pairs))
        elif len(pairs) == 1:
            pair_results = [await _fetch_pair(*pairs[0])]
        else:
            pair_results = []

        for rows, pair_trace in pair_results:
            recovery_trace.extend(pair_trace)
            if rows is None:
                items = []
                break
            matching = []
            for row in rows:
                if scope.get('_admin_source_url'):
                    locator = row.get('locator_json') or {}
                    if locator.get('url') != scope['_admin_source_url']:
                        continue
                if row.get('source_verified', True) is not True:
                    raise ReconstructionError('UNVERIFIED_SOURCE', 'Preview cannot be evidence')
                text = row['text']
                if scope.get('publisher'):
                    from ..vector_retrieval.backend import _derive_publisher
                    if _derive_publisher(row) != scope['publisher']:
                        continue
                metric = scope.get('metric_code')
                if metric and not re.search(r'\(' + re.escape(metric) + r'\)', text):
                    continue
                header = _fold(text.split('\n', 1)[0])
                entity = scope.get('reporting_entity', 'UNKNOWN')
                if doc_type == 'FINANCIAL_STATEMENT' and not reporting_entity_matches(text.split('\n', 1)[0], entity):
                    continue
                basis = scope.get('measure_basis')
                if doc_type == 'FINANCIAL_STATEMENT' and basis == 'YTD' and not re.search(r'\b(?:luy ke|ytd)\b', header):
                    continue
                if (doc_type == 'FINANCIAL_STATEMENT' and basis == 'STANDALONE_QUARTER'
                        and ('luy ke' in header or 'ytd' in header)):
                    continue
                if row['chunk_id'] in seen:
                    continue
                seen.add(row['chunk_id'])
                content_hash = hashlib.sha256(text.encode('utf-8')).hexdigest()
                if content_hash != row['content_hash'].strip():
                    raise ReconstructionError('HASH_MISMATCH', 'Indexed text differs')
                matching.append(dict(
                    evidence_id=row['chunk_id'], chunk_id=row['chunk_id'], source_id=row['document_id'],
                    source_type='BCTN' if doc_type == 'ANNUAL_REPORT' else 'BCTC' if doc_type == 'FINANCIAL_STATEMENT' else doc_type,
                    title=row['title'], passage=text,
                    source_url=row.get('source_url'),
                    source_sha256=row['source_sha256'].strip(), content_sha256=content_hash,
                    source_verified=True, locator=row['locator_json'],
                    score={'type': row.get('score_type') or ('RRF' if self.backend == 'hybrid' else 'COSINE_SIMILARITY'), 'value': float(row['score'])},
                ))
                if len(matching) == 5:
                    break
            # Every explicitly requested company/period must have evidence.
            if not matching:
                items = []
                break
            items.extend(matching)
        return dict(schema_version='1.1', query_id=str(uuid.uuid4()),
                    data_version={'kind': 'INDEX', 'id': corpus['index_version_id']},
                    corpus_version_id=self.corpus_version_id, items=items,
                    retrieval_backend=self.backend,retrieval_trace=recovery_trace)


def citation_title(citation, scope):
    """Feed citations (news, price, FinMind trend/health) and annual reports keep their own title."""
    kind = citation.get('source_type')
    if kind in ('NEWS', 'PRICE', 'PRICE_TREND', 'FINANCIAL_HEALTH', 'BCTN'):
        return citation.get('title') or ('Báo cáo thường niên' if kind == 'BCTN' else 'Nguồn thị trường')
    return 'Báo cáo tài chính ' + ', '.join(scope.get('companies', []))


class LiveResearchService:
    execution_mode = 'LIVE'

    def __init__(self, retriever, *, provider=None, limits=None, retrieval_timeout=120, market=None, admin_news=None, hybrid_router=None,
                 limits_source=None, prices=None, intent_classifier=None, route_runner=None, intraday_reader=None, daily_budget_gate=None,
                 ai_first=False):
        self.retriever, self.provider = retriever, provider
        self.ai_first = bool(ai_first)
        self.prices = prices
        self.intraday_reader = intraday_reader
        self.daily_budget_gate = daily_budget_gate
        # Optional sync callable (question, context) -> v2 classification (Nhân's classify_intent).
        self.intent_classifier = intent_classifier
        self.market = market
        self.admin_news = admin_news
        self.hybrid_router = hybrid_router
        self.route_runner = route_runner
        self.limits = limits or Limits.load()
        self.budget = Budget(self.limits)
        # Optional callable returning the limits to use for the next request (admin overrides).
        self.limits_source = limits_source
        self.retrieval_timeout = retrieval_timeout

    def _source_reference(self, result, previous_result):
        previous = previous_result or {}
        old_scope = previous.get('scope', {})
        same_scope = all(result['scope'].get(key) == old_scope.get(key)
                         for key in ('companies', 'periods', 'metric_code', 'reporting_entity', 'source_type',
                                     'measure_basis', 'publisher'))
        answer = previous.get('answering') or {}
        if not same_scope or answer.get('status') != 'DRAFT_READY' or not answer.get('citations'):
            previous_scope = copy.deepcopy(result['scope'])
            choice = apply_clarification({'decision': 'ASK_CLARIFICATION', 'reason_code': 'NO_REFERENCED_EVIDENCE',
                                         'scope': result['scope'],
                                         'message': 'Chưa có câu trả lời có nguồn trong phạm vi hiện tại. Bạn muốn tra cứu chỉ tiêu hoặc tin tức nào?'},
                                        previous_scope, _vn_today())
            result.update(status=choice['decision'], reason_code=choice['reason_code'], message=choice['message'],
                          clarification_options=choice.get('clarification_options', []))
            result['clarification'] = result['message']
            return result
        try:
            from .conversation_summary import saved_evidence
            evidence = saved_evidence(previous)
            for citation in answer['citations']:
                item = evidence.get(citation.get('evidence_id'))
                if item is None or any(citation.get(key) != item.get(key)
                                       for key in ('source_id', 'chunk_id', 'source_sha256', 'locator')):
                    raise CitationError('INVALID_CITATION')
        except CitationError:
            result.update(status='INSUFFICIENT_EVIDENCE', reason_code='INVALID_EVIDENCE',
                          message='Chưa xác minh được nguồn đã lưu của câu trả lời trước.')
            return result
        citations = copy.deepcopy(answer['citations'])
        parts = ['Nguồn của câu trả lời trước:']
        from .saved_source_reference import source_reference_metadata
        for number, citation in enumerate(citations, 1):
            citation.setdefault('citation_number', number)
            if previous.get('evidence_packs'):
                symbol = citation.get('locator', {}).get('symbol')
                title = citation.get('title') or citation_title(citation, {'companies': [symbol] if symbol else []})
            else:
                title = citation_title(citation, old_scope)
            section = citation['locator'].get('section')
            metadata=source_reference_metadata(citation,evidence[citation['evidence_id']])
            parts.append(f"[{citation['citation_number']}] {title}"+(f' — {section}' if section and section!='Nội dung' else '')
                +'\n'+'\n'.join(metadata))
        manifest = copy.deepcopy(answer.get('manifest', {}))
        manifest['referenced_model'] = manifest.get('model_returned')
        manifest['model_returned'] = None
        manifest['response_mode'] = 'SAVED_SOURCE_REFERENCE'
        manifest.setdefault('components', {})['gemini'] = False
        result.update(status='EVIDENCE_READY', reason_code='SOURCE_REFERENCE',
                      presentation={**copy.deepcopy(previous.get('presentation') or {}),'sources':'USED_LINKS'},
                      evidence_pack=copy.deepcopy(previous['evidence_pack']), query_id=previous.get('query_id'),
                      answering={'status': 'DRAFT_READY', 'reason_code': 'SOURCE_REFERENCE',
                                 'message': 'Nguồn đã lưu của câu trả lời trước; không tìm kiếm hoặc sinh lại.',
                                 'draft': '\n\n'.join(parts), 'claims': [], 'citations': citations,
                                 'manifest': manifest, 'cautions': [], 'budget': self.budget.snapshot(),
                                 'trace': [{'event': 'saved_source_reference'}]})
        if previous.get('evidence_packs'):
            result['evidence_packs'] = copy.deepcopy(previous['evidence_packs'])
        return result

    async def _absent_from_corpus(self, scope):
        """(asked companies without any report in the serving corpus, companies that have reports).

        The corpus itself is the source of truth, so this follows whatever corpus is being served. It is
        asked only after a search found nothing, and never fails the answer.
        """
        if scope.get('source_type') not in ('BCTC', 'BCTN', 'COMPANY_PROFILE', 'COMPANY_OVERVIEW'):
            return [], []
        lookup = getattr(self.retriever, 'corpus_companies', None)
        if lookup is None:
            return [], []
        try:
            available = list(await asyncio.wait_for(lookup(), 10))
        except Exception:
            return [], []
        if not available:
            return [], []
        return [symbol for symbol in scope.get('companies') or [] if symbol not in available], available

    async def _missing_companies(self, companies):
        """(asked companies the serving corpus has no report of, the companies it has); ([], []) when unknown."""
        lookup = getattr(self.retriever, 'corpus_companies', None)
        if lookup is None:
            return [], []
        try:
            available = list(await asyncio.wait_for(lookup(), 10))
        except Exception:
            return [], []
        return ([symbol for symbol in companies if symbol not in available], available) if available else ([], [])

    def _current_limits(self):
        """Limits for this request: the admin overrides when configured, else the fixed ones."""
        if self.limits_source is None:
            return self.limits

        try:
            limits = self.limits_source()
        except Exception:
            return self.limits
        provider = self.provider
        from ..b1_answering.providers.gemini import GeminiProvider
        from ..b1_answering.providers.failover import FailoverProvider
        if isinstance(provider, (GeminiProvider, FailoverProvider)):
            provider.limits = limits           # keeps the HTTP timeout in step with the limits
        return limits

    async def _annual_report_precheck(self,decision):
        from .report_availability import explicit_annual_scope,availability_result
        scope=explicit_annual_scope(decision)
        lookup=getattr(self.retriever,'annual_report_years',None)
        if scope is None or lookup is None:return None
        try:
            inventory=await asyncio.wait_for(lookup(scope['companies']),5)
            return availability_result(scope,inventory)
        except TimeoutError:
            return availability_result(scope,failure='REPORT_AVAILABILITY_TIMEOUT')
        except Exception:
            return availability_result(scope,failure='REPORT_AVAILABILITY_UNAVAILABLE')

    async def answer(self, question, session_id, context=None, *, previous_result=None, today=None):
        # The API caches this service. Never attach request usage to that shared
        # instance or reset it in place: concurrent users would share/reset it.
        # A shallow request worker keeps pooled retrievers/providers reusable,
        # while every route and fallback in this turn receives the same budget.
        today = today or _vn_today()
        worker = copy.copy(self)
        worker.limits = self._current_limits()
        worker.budget = Budget(worker.limits, daily_budget_gate=self.daily_budget_gate)
        raw_question = question
        question = normalize_user_text(question, context)
        from .small_talk import refusal_suggestions
        from .conversational_followups import price_followup,source_unit_reply
        unit_reply=source_unit_reply(question,context,previous_result)
        if unit_reply is not None:return unit_reply
        question=price_followup(question,context,today) or question
        from .report_availability import annual_year_followup
        question=annual_year_followup(question,context) or question
        if ((context or {}).get('source_type')=='NEWS' and re.fullmatch(
                r'(?:tom tat|rut gon)(?: ngan gon| y chinh)?(?: lai)?(?: di| nhe| giup toi| giup minh)?',_fold(question).strip(' .?!'))):
            question='Tóm tắt bài này'
        from .conversation_actions import company_switch_question
        from .investor_focus import FOCUS_LABEL, parse_statement
        stated, rest = parse_statement(question)
        if stated:
            # The investing style the user states about themself lasts for the rest of this chat.
            had_style = bool((context or {}).get('_investor_focus'))
            context = {k: v for k, v in (context or {}).items() if k != '_investor_focus'}
            if stated != 'RESET':
                context['_investor_focus'] = {'focus': stated, 'source': 'STATED'}
            if not rest and (stated != 'RESET' or had_style) and (not self.ai_first or stated == 'RESET'):
                message = ('Đã bỏ hướng đầu tư đã ghi nhận; các phân tích sau sẽ trình bày chung.' if stated == 'RESET' else
                           f'Đã ghi nhận: các phân tích sau sẽ theo hướng {FOCUS_LABEL[stated]}. '
                           'Muốn đổi, hãy nói “phân tích theo hướng ngắn hạn” hoặc “phân tích chung”.')
                return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                            b1_decision='ACKNOWLEDGE', status='GREETING',
                            reason_code='INVESTOR_FOCUS_CLEARED' if stated == 'RESET' else 'INVESTOR_FOCUS_SET',
                            message=message, scope=context, evidence_pack=None, errors=[])
            # The question goes on without the style clause, so it is neither refused for "đang đầu tư" nor
            # replayed later (còn BID thì sao?) with a style the user has since changed.
            question = rest or question
        from .followup_scope import company_continuation
        from .hybrid_router.decision_engine import DEFAULT_COMPANIES
        old_companies=(context or {}).get('companies') or []
        if len(old_companies)>1 and not self.ai_first:
            choices=set(TICKERS)|set(registered_symbols())
            if company_continuation(question,choices,DEFAULT_COMPANIES):
                return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                    b1_decision='ASK_CLARIFICATION',status='ASK_CLARIFICATION',reason_code='AMBIGUOUS_CONTEXT',
                    message='Câu trước đang nói đến nhiều công ty. Bạn muốn xem riêng mã mới hay so sánh với công ty nào?',
                    scope=copy.deepcopy(context),evidence_pack=None,errors=[])
        question = company_switch_question(question, context) or question
        worker._raw_question = raw_question
        result = await worker._answer_turn(question, session_id, context,
            previous_result=previous_result, today=today)
        if (result.get('status') == 'UNSUPPORTED' or result.get('reason_code') == 'UNRECOGNIZED_QUESTION') and not result.get('suggestions'):
            result['suggestions'] = refusal_suggestions(question, result.get('scope') or context or {})
        # An empty scope is a reset ("/new"): nothing from the old conversation is carried into it.
        if result.get('scope') and (context or {}).get('_investor_focus'):
            result['scope'].setdefault('_investor_focus', copy.deepcopy(context['_investor_focus']))
        if result.get('scope') and result.get('status') != 'GREETING':
            # Kept for the next turn's "còn <công ty> thì sao?"; a clarification keeps the question it clarifies.
            last = (context or {}).get('_last_question') if result.get('status') == 'ASK_CLARIFICATION' else question
            if last:
                result['scope']['_last_question'] = last
        if isinstance(result.get('answering'), dict):
            result['answering']['budget_scope'] = 'REQUEST'
        return result

    async def _answer_screening(self, question, context):
        """"Mã/doanh nghiệp nào đang tăng/phát triển": a fact-based list from the DB, or None for other questions.
        Runs before the intent gate, so "mã nào đáng đầu tư" gets the list instead of a refusal."""
        trend_reader = getattr(self.market, 'trend_reader', None)
        health_reader = getattr(self.market, 'screening_health_reader', None)
        if self.prices is None or trend_reader is None:
            return None
        from .screening import is_screening_question, render_screen
        if not is_screening_question(question):
            return None
        symbols = sorted(await self.prices.symbols())
        if not is_screening_question(question, symbols):
            return None
        try:
            async with stage('retrieval'):
                healths = await health_reader(symbols) if health_reader is not None else {}
        except Exception:
            logger.warning('screening_health_unavailable')
            healths = {}
        # Only codes with full data (BCTC in the DB) are screened; a new code joins once its BCTC is loaded.
        symbols = [s for s in symbols if s in healths]
        async with stage('retrieval'):
            trends = await asyncio.gather(*(trend_reader(s) for s in symbols), return_exceptions=True)
        ok_trends = {s: t for s, t in zip(symbols, trends) if isinstance(t, dict)}
        skipped = sum(1 for t in trends if isinstance(t, BaseException))
        as_of = max((t.get('as_of') or '' for t in ok_trends.values()), default='')
        focus = ((context or {}).get('_investor_focus') or {}).get('focus')
        draft = render_screen(ok_trends, healths, str(as_of), focus, skipped=skipped)
        return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='SCREENING', status='EVIDENCE_READY', reason_code='SCREENING_READY',
                    message=draft, scope=copy.deepcopy(context or {}), evidence_pack=None, errors=[],
                    answering={'status': 'DRAFT_READY', 'reason_code': 'SCREENING_READY', 'draft': draft,
                               'claims': [], 'citations': [], 'budget': self.budget.snapshot(),
                               'manifest': {'mode': 'B1', 'response_mode': 'SCREENING',
                                            'components': {'gemini': False}},
                               'trace': [{'event': 'screening', 'symbols': len(symbols), 'skipped': skipped}]})

    async def _answer_trend(self, question, context):
        """"Xu hướng ngắn hạn của X", "X tăng hay giảm": labels and numbers straight from the stored price trend."""
        trend_reader = getattr(self.market, 'trend_reader', None)
        if self.prices is None or trend_reader is None:
            return None
        from .trend_question import trend_request, render_trend
        request = trend_request(question, context, await self.prices.symbols())
        if request is None:
            return None
        async with stage('retrieval'):
            trends = await asyncio.gather(*(trend_reader(s) for s in request['symbols']), return_exceptions=True)
        ok = {s: t for s, t in zip(request['symbols'], trends) if isinstance(t, dict)}
        scope = {'companies': request['symbols'], 'source_type': 'PRICE',
                 '_trend_request': {'horizons': request['horizons']}}
        if len(ok) != len(trends):
            logger.warning('trend_unavailable %s', [s for s in request['symbols'] if s not in ok])
            return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE', b1_decision='SEARCH',
                        status='SYSTEM_UNAVAILABLE', reason_code='PRICE_TREND_UNAVAILABLE',
                        message='Chưa đọc được dữ liệu giá để tính xu hướng; vui lòng thử lại.',
                        scope=scope, evidence_pack=None, errors=[])
        draft = render_trend(ok, request['horizons'], request['claim'])
        return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='PRICE_TREND', status='EVIDENCE_READY', reason_code='PRICE_TREND_READY',
                    message=draft, scope=scope, evidence_pack=None, errors=[],
                    answering={'status': 'DRAFT_READY', 'reason_code': 'PRICE_TREND_READY', 'draft': draft,
                               'claims': [], 'citations': [], 'budget': self.budget.snapshot(),
                               'manifest': {'mode': 'B1', 'response_mode': 'PRICE_TREND',
                                            'components': {'gemini': False}},
                               'trace': [{'event': 'price_trend', 'symbols': request['symbols'],
                                          'horizons': request['horizons']}]})

    async def _answer_yoy(self, question, context):
        """"So sánh lợi nhuận với năm ngoái": the latest period against the same period last year, from the DB;
        a rewritten full-year question when the DB has no verified pair."""
        reader = getattr(self.market, 'yoy_reader', None)
        if self.prices is None or reader is None:
            return None
        from .yoy_question import corpus_question, yoy_request, render_yoy
        request = yoy_request(question, context, await self.prices.symbols())
        if request is None:
            return None
        try:
            async with stage('retrieval'):
                comparison = await reader(request['symbol'], request['metrics'])
            rewritten = corpus_question(request, comparison) if comparison else None
            if rewritten:
                return rewritten
            draft = render_yoy(request['symbol'], comparison, request['metrics'], request['year'])
        except Exception as exc:
            logger.warning('yoy_unavailable (%s)', type(exc).__name__)
            return None
        if draft is None:
            return None
        return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='YOY_COMPARISON', status='EVIDENCE_READY', reason_code='YOY_COMPARISON_READY',
                    message=draft, scope={'companies': [request['symbol']]}, evidence_pack=None, errors=[],
                    answering={'status': 'DRAFT_READY', 'reason_code': 'YOY_COMPARISON_READY', 'draft': draft,
                               'claims': [], 'citations': [], 'budget': self.budget.snapshot(),
                               'manifest': {'mode': 'B1', 'response_mode': 'YOY_COMPARISON',
                                            'components': {'gemini': False, 'deterministic_calculation': True}},
                               'trace': [{'event': 'yoy_comparison', 'symbol': request['symbol'],
                                          'metrics': request['metrics']}]})

    @stage('intent')
    async def _classify_intent(self, question, context):
        """Nhân's v2 classification, or None when the classifier is off, fails, is too slow, or the result
        breaks Huyền's 04.2 v2 contract (stale or forged rule evidence)."""
        if self.intent_classifier is None:
            return None
        try:
            classified = await asyncio.wait_for(
                asyncio.to_thread(self.intent_classifier, question, context), INTENT_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.warning('intent_classifier_timeout')
            return None
        except RuntimeError as exc:
            if str(exc) == 'INTENT_MODEL_WARMING':
                logger.info('intent_classifier_warming')
            else:
                logger.warning('intent_classifier_unavailable (%s)',type(exc).__name__)
            return None
        except Exception as exc:
            logger.warning('intent_classifier_unavailable (%s)',type(exc).__name__)
            return None
        return classified if intent_gate.decide(classified, question) is not None else None

    async def _apply_intent(self, classified, question, decision, context, today):
        """Use the v2 label only where the rules would ask again. Huyền's 04.2 v2 decides with the company the
        chat verified; a classifier guess is confirmed by the Gemini fallback (07.2). Any failure keeps the
        rules' clarification."""
        companies = decision['scope'].get('companies') or []
        decided = intent_gate.decide(classified, question, companies[0] if len(companies) == 1 else None)
        if decided is None:
            return decision, None
        label = decided['intent_label'] or (decided.get('classification_evidence') or {}).get('intent_label')
        trace = dict(label=label, decision=decided['decision'], source=decided.get('source'), applied=False)
        if decision['decision'] != 'ASK_CLARIFICATION':
            return decision, trace
        if decided['decision'] not in ('SEARCH', 'REFUSE', 'NEED_FALLBACK'):
            return decision, {**trace, 'reason': decided['reason_code']}
        route = decided['route']
        if decided['decision'] == 'NEED_FALLBACK':
            trace['source'] = 'AI'
            if self.provider is None:
                return decision, {**trace, 'reason': 'PROVIDER_NOT_CONFIGURED'}
            checked = await intent_gate.ask_fallback(self.provider, self.budget, decided, question)
            if checked['label'] is None:
                return decision, {**trace, 'reason': checked['reason']}
            label, route = checked['label'], checked['route']
            trace['label'] = label
            if route != 'REFUSE' and label not in AI_REROUTE_LABELS:
                # No rule saw price/news/profile words here, and "giá X hôm nay" would replace what the user
                # asked (e.g. RSI) with a different question: the AI alone cannot confirm that rewrite.
                return decision, {**trace, 'reason': 'AI_LABEL_NOT_CONFIRMED'}
        if route == 'REFUSE':
            trace['applied'] = True
            return dict(decision, decision='UNSUPPORTED', reason_code='INTENT_OUT_OF_SCOPE',
                        message=OUT_OF_SCOPE_MESSAGE), trace
        template = _CANONICAL_QUESTION.get(label)
        if template and _TIME_REFERENCE.search(_fold(question)):
            return decision, {**trace, 'reason': 'PERIOD_NOT_KEPT'}
        if template and len(companies) == 1:
            rerouted = analyze_live(template.format(companies[0]), context, today=today)
            if rerouted['decision'] != 'ASK_CLARIFICATION':
                trace['applied'] = True
                return rerouted, trace
        return decision, trace

    async def _answer_turn(self, question, session_id, context=None, *, previous_result=None, today=None, _nlu_rewritten=False, _allow_split=True):
        if _allow_split and not _nlu_rewritten:
            from .small_talk import small_talk_reply, strip_leading_courtesy
            pending = bool((context or {}).get('_clarification_state'))
            raw_q = getattr(self, '_raw_question', None)
            self._raw_question = None
            candidates = (raw_q, question) if raw_q and raw_q != question and normalize_user_text(raw_q, context) == question else (question,)
            for candidate_q in candidates:
                chat = small_talk_reply(candidate_q, session_id, context, pending_clarification=pending)
                if chat is not None:
                    return chat
            stripped = strip_leading_courtesy(question) or (strip_leading_courtesy(raw_q) if raw_q in candidates else None)
            if stripped:
                question = normalize_user_text(stripped, context)
            if self.ai_first and self.provider is not None and not pending:
                norm_check = _fold(question).strip(' .?!')
                is_reset = norm_check in ('/moi', '/new')
                is_source_ref = bool(re.fullmatch(
                    r'(?:nguon(?: dau| o dau| nao|(?: cua)? cau (?:tra loi )?(?:truoc|vua roi))?|xem nguon|cho (?:toi |minh |t )?xem nguon|trich dan(?: dau| nao)?)',
                    norm_check,
                ))
                is_direct_url = bool(
                    self.admin_news is not None
                    and re.search(r'https?://(?:www\.)?(?:fireant\.vn/bai-viet/|cafef\.vn/[^\s<>"\']+\.chn)', question)
                )
                is_greeting = bool(_GREETING.fullmatch(norm_check))
                if is_reset or is_source_ref or is_direct_url or is_greeting:
                    pass
                elif re.fullmatch(r'\d+\s*[+\-*/]\s*\d+\s*=?', norm_check):
                    return dict(
                        request_id=str(uuid.uuid4()),
                        query_id=None,
                        execution_mode='LIVE',
                        b1_decision='UNSUPPORTED',
                        status='UNSUPPORTED',
                        reason_code='INTENT_OUT_OF_SCOPE',
                        message='FinMind là trợ lý phân tích dữ liệu tài chính & chứng khoán Việt Nam (ví dụ: giá, BCTC, ban lãnh đạo, tin tức của FPT, VCB, MBB...), không hỗ trợ giải toán thông thường.',
                        scope=copy.deepcopy(context or {}),
                        evidence_pack=None,
                        errors=[],
                    )
                else:
                    from .context_policy import unrecognized_input
                    norm_tokens = re.findall(r'\w+', norm_check)
                    if (
                        len(norm_tokens) <= 2
                        and not any(ch.isdigit() for ch in norm_check)
                        and unrecognized_input(question, context)
                    ):
                        return dict(
                            request_id=str(uuid.uuid4()),
                            query_id=None,
                            execution_mode='LIVE',
                            b1_decision='ASK_CLARIFICATION',
                            status='ASK_CLARIFICATION',
                            reason_code='UNRECOGNIZED_QUESTION',
                            message='Chưa hiểu nội dung bạn vừa gửi. Bạn nhập lại mã cổ phiếu hoặc câu hỏi tài chính giúp mình nhé (ví dụ: "Giá FPT hiện tại", "Lợi nhuận VCB 2025").',
                            scope=copy.deepcopy(context or {}),
                            evidence_pack=None,
                            errors=[],
                            clarification_options=[],
                            presentation={'sources': 'HIDDEN'},
                        )
                    from .ai_orchestrator import answer_with_ai_orchestrator
                    ai_res = await answer_with_ai_orchestrator(
                        self,
                        question,
                        session_id,
                        context,
                        previous_result=previous_result,
                        today=today or _vn_today(),
                    )
                    if ai_res is not None:
                        return ai_res
            if not pending:
                from .compound_questions import merge_compound, split_compound
                parts = split_compound(question, set(TICKERS) | set(registered_symbols()))
                if len(parts) > 1:
                    parts_results = []
                    for part in parts:
                        part_res = await self._answer_turn(
                            part, session_id, context,
                            previous_result=previous_result, today=today, _allow_split=False,
                        )
                        parts_results.append((part, part_res))
                    return merge_compound(parts_results, render_live_response, self.budget.snapshot())
        context = question_context(question, context, today or _vn_today())
        interpreted = normalize_user_text(question, context)
        # CONTENT has a source-bound user question, not a metric/role slot.
        # Rebind that question for an explicit company-only continuation.
        if (context or {}).get('_content_question'):
            from .followup_scope import company_continuation
            from .hybrid_router.decision_engine import DEFAULT_COMPANIES
            choices=[s for s in set(TICKERS)|set(registered_symbols()) if re.search(r'\b'+s.lower()+r'\b',_fold(interpreted))]
            if len(choices)==1 and company_continuation(interpreted,choices,DEFAULT_COMPANIES):
                interpreted=_annual_company_question(context['_content_question'],context,choices)
                context={**context,'companies':choices}
        detailed_profile = profile_detail_question(interpreted, context)
        if detailed_profile:
            interpreted = detailed_profile
            # Drop the profile-only source filter and any stale person/period.
            context = {'companies': list(context['companies'])}
        if is_contextual_overview(interpreted):
            companies = (context or {}).get('companies') or []
            if len(companies) != 1:
                return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='ASK_CLARIFICATION', status='ASK_CLARIFICATION',
                    reason_code='AMBIGUOUS_CONTEXT' if companies else 'MISSING_COMPANY',
                    message='Bạn muốn xem tổng quan công ty nào? Vui lòng chọn một mã.',
                    scope={'companies': list(companies), 'source_type': 'COMPANY_PROFILE', 'topic': 'COMPANY_PROFILE'},
                    evidence_pack=None, errors=[])
            interpreted = 'Thông tin công ty ' + companies[0]
        if is_list_followup(interpreted):
            prior = (context or {}).get('_hybrid_context') or context or {}
            graph_topic = prior.get('topic') and prior.get('route_hint') in ('GRAPH', 'BOTH')
            news_topic = ((context or {}).get('_market_request') or {}).get('kind') == 'NEWS'
            annual_topic = (context or {}).get('source_type') == 'BCTN' and (context or {}).get('_annual_question')
            if not graph_topic and not news_topic and not annual_topic:
                return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='ASK_CLARIFICATION', status='ASK_CLARIFICATION', reason_code='MISSING_LIST_SUBJECT',
                    message='Bạn muốn liệt kê nội dung nào? Ví dụ: công ty con, thành viên HĐQT hoặc các tin vừa hỏi.',
                    scope=copy.deepcopy(context or {}), evidence_pack=None, errors=[])
        norm = _fold(interpreted).strip(' .?!')
        if _GREETING.fullmatch(norm):
            return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                b1_decision='GREETING', status='GREETING', reason_code='GREETING',
                message='Chào bạn! Bạn có thể hỏi thông tin công ty, nhân sự, báo cáo hoặc tin tức của doanh nghiệp.',
                scope=copy.deepcopy(context or {}), evidence_pack=None, errors=[])
        from .system_help import answer_system_question, classify_system_question
        system_q = classify_system_question(interpreted)
        if system_q is not None:
            return await answer_system_question(
                system_q, retriever=self.retriever, prices=self.prices, budget=self.budget, context=context
            )
        from .context_policy import unrecognized_input
        if unrecognized_input(interpreted,context):
            return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                b1_decision='ASK_CLARIFICATION',status='ASK_CLARIFICATION',reason_code='UNRECOGNIZED_QUESTION',
                message='Chưa hiểu nội dung bạn vừa gửi. Bạn viết lại câu hỏi giúp tôi nhé.',
                scope=copy.deepcopy(context or {}),evidence_pack=None,errors=[],clarification_options=[],
                presentation={'sources':'HIDDEN'})
        screened = await self._answer_screening(interpreted, context)
        if screened is not None:
            return screened
        compared = await self._answer_yoy(interpreted, context)
        if isinstance(compared, str):
            interpreted = compared
            context = {'companies': list((context or {}).get('companies') or [])}
        elif compared is not None:
            return compared
        trended = await self._answer_trend(interpreted, context)
        if trended is not None:
            return trended
        from .conditional_assessment import assessment_request
        from .conversational_followups import blocked_decision
        blocked=blocked_decision(interpreted,context,registered_symbols())
        if blocked is not None:return await self._answer_conditional_assessment(blocked,today)
        assessment=assessment_request(interpreted,context)
        if assessment is not None:
            return await self._answer_conditional_assessment(assessment,today)
        if self.prices is not None:
            priced=await self.prices.answer(interpreted,today,context=context)
            if priced is not None:
                if priced.get('answering'):priced['answering']['budget']=self.budget.snapshot()
                return priced
        # A supplied article URL identifies its own issuer, even without a ticker.
        if self.admin_news is not None and re.search(r'https?://(?:www\.)?(?:fireant\.vn/bai-viet/|cafef\.vn/[^\s<>"\']+\.chn)',interpreted):
            indexed = await self.admin_news.answer(interpreted,session_id,provider=self.provider,
                limits=self.limits,budget=self.budget)
            if indexed is not None:return indexed
        news_decision = news_reference(interpreted, context, previous_result) or analyze_live(interpreted, context, today=today)
        if news_decision['reason_code'] == 'AMBIGUOUS_MARKET_SUBJECT':
            # Clarify before any model, content, graph or admin-news fallback.
            return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                        b1_decision='ASK_CLARIFICATION', status='ASK_CLARIFICATION',
                        reason_code=news_decision['reason_code'], message=news_decision['message'],
                        clarification=news_decision['message'],
                        clarification_options=news_decision['clarification_options'],
                        scope=news_decision['scope'], evidence_pack=None, errors=[])
        unavailable_report=await self._annual_report_precheck(news_decision)
        if unavailable_report is not None:return unavailable_report
        from .hybrid_router.intent_policy import contains, GRAPH_TERMS
        from .hybrid_router.decision_engine import _normalize as router_normalize
        relationship_news = contains(router_normalize(interpreted), GRAPH_TERMS)
        article_action = (news_decision['scope'].get('_market_request') or {}).get('action', 'LIST')
        if (news_decision['decision'] == 'MARKET_LOOKUP' and news_decision['scope'].get('source_type') == 'NEWS'
                and (not relationship_news or article_action != 'LIST')):
            # A named article must bind to the published source before the
            # general news path ranks other articles about the same ticker.
            if (self.admin_news is not None and (article_action == 'DETAIL'
                    or (article_action == 'SUMMARY' and article_query(interpreted)))):
                indexed = await self.admin_news.answer(interpreted, session_id, provider=self.provider,
                                                       limits=self.limits, budget=self.budget)
                if indexed is not None: return indexed
            return await self._answer_stored_news(interpreted, news_decision['scope'])
        structured_financial=(news_decision['scope'].get('source_type')=='BCTC'
            and bool(news_decision['scope'].get('metric_code') or news_decision['scope'].get('_pending_metric'))
            and not contains(router_normalize(without_metrics(_fold(interpreted))),GRAPH_TERMS))
        intent = None if structured_financial else await self._classify_intent(interpreted, context)
        early = intent_gate.decide(intent, interpreted) if intent is not None else None
        if early is not None and early['decision'] == 'REFUSE' and not self.ai_first:
            # Rules found advice, prediction or a non-financial request: refuse before any price, graph or news search.
            return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                        b1_decision='UNSUPPORTED', status='UNSUPPORTED', reason_code='INTENT_OUT_OF_SCOPE',
                        message=OUT_OF_SCOPE_MESSAGE, scope=copy.deepcopy(context or {}), evidence_pack=None, errors=[],
                        intent=dict(label=early['intent_label'], decision='REFUSE', source='RULES', applied=True))
        if self.prices is not None:
            # Historical price questions are arithmetic on stored bars, not reading: answer them exactly.
            priced = await self.prices.answer(interpreted, today, context=context)
            if priced is not None:
                if priced.get('answering'):
                    priced['answering']['budget'] = self.budget.snapshot()
                return priced
        from .hybrid_router.intent_policy import PROFILE_TERMS, contains
        explicit_profile = company_overview_question(norm) or contains(norm, PROFILE_TERMS) or bool(re.search(r'\bthong tin\s+(?:cong ty\s+)?(?:' + '|'.join(s.lower() for s in registered_symbols()) + r')\b', norm))
        bare_company = norm.upper() in (set(TICKERS) | set(registered_symbols()))
        prior = (context or {}).get('_hybrid_context') or context or {}
        pending_company = not prior.get('companies') and bool(prior.get('position_code') or prior.get('person_name') or prior.get('metric_code') or prior.get('_pending_metric'))
        if explicit_profile or (bare_company and not pending_company):
            # A new company topic must not inherit an old person/role/financial filter.
            context = {'companies': list((context or {}).get('companies') or [])}
            if bare_company:
                interpreted = 'Thông tin công ty ' + norm.upper()
        text_decision=analyze_live(interpreted,context,today=today)
        # Explicit quotes belong to the source-bound market service, even when
        # the generic graph router finds relationships for the same ticker.
        market_price = (text_decision['decision'] == 'MARKET_LOOKUP'
                        and text_decision['scope'].get('source_type') == 'PRICE')
        from .context_policy import DETAIL_FOLLOWUP
        # "chi tiết hơn về FPT" right after an analysis: go straight to that analysis, not content/graph/news search.
        analysis_followup = (text_decision['scope'].get('source_type') == 'MARKET_ANALYSIS'
                             and ((context or {}).get('_market_request') or {}).get('kind') == 'ANALYSIS'
                             and bool(re.search(DETAIL_FOLLOWUP, norm)))
        from .financial_operations import plan_operation,answer_operation
        operation=plan_operation(interpreted,text_decision)
        if operation is not None:
            try:
                return await asyncio.wait_for(answer_operation(interpreted,operation,self.retriever,self.budget),self.retrieval_timeout)
            except Exception as exc:
                return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                    b1_decision='SEARCH',status='SYSTEM_UNAVAILABLE',
                    reason_code=getattr(exc,'code','FINANCIAL_OPERATION_TIMEOUT' if isinstance(exc,TimeoutError) else 'FINANCIAL_OPERATION_UNAVAILABLE'),
                    message='Chưa đọc hoặc xác minh đủ các dòng nguồn để đối chiếu; vui lòng thử lại.',
                    scope=operation['scope'],evidence_pack=None,errors=[{'type':type(exc).__name__}])
        async def _try_semantic_nlu(*, allow_company_rewrite=True):
            if _nlu_rewritten or self.provider is None or len(norm.split()) < 3:
                return None
            from .system_help import _mentions_specific_company, answer_system_question, classify_with_llm
            nlu = await classify_with_llm(self.provider, self.budget, interpreted, context=context)
            if nlu is None:
                return None
            action = nlu['action']
            if action in ('COMPANIES', 'CAPABILITIES', 'DATA_COVERAGE'):
                if _mentions_specific_company(norm):
                    # Never answer a company-specific question ("dữ liệu mới nhất về FPT") with generic 10-ticker inventory.
                    if action == 'DATA_COVERAGE':
                        action = 'ANALYSIS'
                    else:
                        return None
                else:
                    sector = nlu['sector'] if nlu['sector'] in ('BANK', 'TECH') else None
                    return await answer_system_question(
                        {'kind': action, 'sector': sector},
                        retriever=self.retriever, prices=self.prices, budget=self.budget, context=context,
                    )
            if action == 'OUT_OF_SCOPE':
                return dict(
                    request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                    b1_decision='UNSUPPORTED', status='UNSUPPORTED', reason_code='INTENT_OUT_OF_SCOPE',
                    message=OUT_OF_SCOPE_MESSAGE, scope=copy.deepcopy(context or {}),
                    evidence_pack=None, errors=[],
                )
            if allow_company_rewrite and action in _CANONICAL_QUESTION and not _TIME_REFERENCE.search(norm):
                sym = nlu.get('symbol')
                known_syms = set(TICKERS) | set(registered_symbols())
                decided_syms = text_decision['scope'].get('companies') or []
                ctx_syms = (context or {}).get('companies') or []
                if sym is None and len(decided_syms) == 1:
                    sym = decided_syms[0]
                if sym is None and len(ctx_syms) == 1:
                    sym = ctx_syms[0]
                if sym and sym in known_syms:
                    rewritten = _CANONICAL_QUESTION[action].format(sym)
                    return await self._answer_turn(
                        rewritten, session_id, {'companies': [sym]},
                        previous_result=previous_result, today=today, _nlu_rewritten=True,
                    )
            return None

        content_scope=None if analysis_followup or market_price else content_fallback_scope(interpreted,text_decision)
        if content_scope is not None:
            from .system_help import _mentions_specific_company
            if not _mentions_specific_company(norm):
                nlu_result = await _try_semantic_nlu(allow_company_rewrite=True)
                if nlu_result is not None:
                    return nlu_result
            content_res = await self._answer_content_question(interpreted, content_scope)
            if content_res.get('status') in ('NO_DATA', 'SYSTEM_UNAVAILABLE') and _mentions_specific_company(norm):
                nlu_result = await _try_semantic_nlu(allow_company_rewrite=True)
                if nlu_result is not None:
                    return nlu_result
            return content_res
        content_companies=text_decision['scope'].get('companies') or []
        if len(content_companies)>1 and not analysis_followup:
            single=copy.deepcopy(text_decision)
            single['scope']['companies']=content_companies[:1]
            if content_fallback_scope(interpreted,single) is not None:
                return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                    b1_decision='ASK_CLARIFICATION',status='ASK_CLARIFICATION',
                    reason_code='AMBIGUOUS_CONTENT_COMPANY',scope=text_decision['scope'],
                    message='Bạn muốn tìm nội dung này cho công ty nào: '+', '.join(content_companies)+'?',
                    clarification_options=[],evidence_pack=None,errors=[])
        if self.hybrid_router is not None and not analysis_followup and not structured_financial and not market_price:
            routed = await self.hybrid_router.answer(interpreted, context, provider=self.provider,
                limits=self.limits, budget=self.budget)
            if routed is not None:
                return routed
        if (self.route_runner is None and relationship_news
                and news_decision['scope'].get('source_type') == 'NEWS' and article_action == 'LIST'):
            return dict(status='SYSTEM_UNAVAILABLE', reason_code='CHAT_ROUTER_UNAVAILABLE',
                        message='Dịch vụ tra cứu quan hệ tạm thời chưa khả dụng. Vui lòng thử lại.',
                        scope=news_decision['scope'], evidence_pack=None, errors=[])
        indexed_news_allowed = (self.admin_news is not None and not analysis_followup and not market_price
            and not annual_requested(_fold(interpreted), context) and not (explicit_profile or bare_company))
        if indexed_news_allowed and self.route_runner is None:
            indexed = await self.admin_news.answer(interpreted, session_id, provider=self.provider,
                                                   limits=self.limits, budget=self.budget)
            # A processed-article lookup that finds nothing must not shadow the general news path
            # (e.g. "tin tức FPT mới nhất" matches an FPT article only by ticker, not by content).
            if indexed is not None and indexed.get('status') != 'NO_DATA': return indexed
        prior_scope = (previous_result or {}).get('scope') or {}
        # Recover only legacy, topic-less clarification state; never override an
        # explicitly active financial/news question or a different company.
        if (context and not context.get('source_type') and not context.get('metric_code')
                and not context.get('_pending_metric') and prior_scope.get('source_type') == 'PRICE'
                and context.get('companies') == prior_scope.get('companies')
                and temporal_reply(_fold(interpreted))):
            context = copy.deepcopy(prior_scope)
        decision = news_reference(interpreted, context, previous_result) or analyze_live(interpreted, context, today=today)
        intent_trace = None
        if intent is not None:
            decision, intent_trace = await self._apply_intent(intent, interpreted, decision, context, today)
        scope = decision['scope']
        # Layer-2 Semantic NLU fallback: when all deterministic rules fell through to a
        # topic-less clarification on a natural sentence, ask the LLM to understand intent
        # (never to invent financial numbers) and route back into verified pipelines.
        if (not _nlu_rewritten and self.provider is not None
                and decision['decision'] == 'ASK_CLARIFICATION'
                and decision['reason_code'] in ('MISSING_METRIC', 'MISSING_COMPANY_AND_METRIC', 'MISSING_INTENT', 'NO_COMPANY_OR_METRIC')
                and not scope.get('metric_code') and not scope.get('_pending_metric')
                and len(norm.split()) >= 3):
            nlu_result = await _try_semantic_nlu(allow_company_rewrite=True)
            if nlu_result is not None:
                return nlu_result
        result = dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                      b1_decision=decision['decision'], status=decision['decision'],
                      reason_code=decision['reason_code'], message=decision['message'], scope=scope,
                      clarification=decision['message'] if decision['decision'] in ('ASK_CLARIFICATION', 'CLARIFICATION_STALLED') else None,
                      clarification_options=decision.get('clarification_options', []),
                      evidence_pack=None, errors=[])
        if self.intent_classifier is not None:
            result['intent'] = intent_trace  # None when the classifier was unavailable for this turn
        if decision['decision'] == 'RESOLVE_REFERENCE':
            if ((previous_result or {}).get('evidence_pack') or {}).get('schema_version') == 'router-v1':
                from .routed_answer import reference_routed_answer
                return reference_routed_answer(previous_result)
            return self._source_reference(result, previous_result)
        if decision['decision'] == 'MARKET_LOOKUP':
            return await self._answer_market(interpreted, result, previous_result)
        if (decision['decision'] == 'ASK_CLARIFICATION' and scope.get('companies')
                and decision['reason_code'] in ('MISSING_METRIC', 'MULTIPLE_METRICS', 'MISSING_PERIOD', 'MISSING_YEAR')):
            # Asking "which metric?" about a company the corpus does not hold would only lead to a dead end.
            absent, available = await self._missing_companies(scope['companies'])
            if absent and len(absent) == len(scope['companies']):
                result.update(status='NO_DATA', b1_decision='NO_DATA', reason_code='COMPANY_NOT_IN_CORPUS', clarification=None,
                              clarification_options=[],
                              message=f"Kho tài liệu chưa có báo cáo của {', '.join(absent)}. "
                                      f"Hiện có báo cáo của {len(available)} mã: {', '.join(available)}.")
                return result
        # The contextual web bridge is authoritative when configured. Its None
        # means VECTOR continues here; the legacy runner would plan the turn a
        # second time without context and can override the already chosen source.
        if (self.route_runner is not None and self.hybrid_router is None and decision.get('reason_code') not in
                ('UNSUPPORTED_ADVICE', 'NEW_CONVERSATION')):
            try:
                routed = await self.route_runner(interpreted)
            except Exception:
                result.update(status='SYSTEM_UNAVAILABLE', reason_code='ROUTED_ANSWER_UNAVAILABLE',
                              message='Không thể kiểm tra tuyến dữ liệu đã chọn; vui lòng thử lại.')
                return result
            if routed is not None:
                routed['request_id'] = result['request_id']
                return routed
        # The legacy route runner, like WebChatRouter above, owns GRAPH/BOTH
        # questions. Only try an article lookup after it declines the question.
        if indexed_news_allowed and self.route_runner is not None:
            indexed = await self.admin_news.answer(interpreted, session_id, provider=self.provider,
                                                   limits=self.limits, budget=self.budget)
            if indexed is not None and indexed.get('status') != 'NO_DATA': return indexed
        if decision['decision'] != 'SEARCH': return result
        label = ('Hồ sơ doanh nghiệp' if scope.get('source_type') == 'COMPANY_PROFILE'
                 else metric_label(scope['metric_code']) if scope.get('metric_code') else 'tin tức')
        query = (f"Báo cáo thường niên {' '.join(scope['companies'])}. {scope.get('_annual_question', interpreted)}"
                 if scope.get('source_type') == 'BCTN' else
                 f"{label} {' '.join(scope.get('companies') or [])} {' '.join(scope.get('periods') or [])}. {interpreted}")
        try:
            pack = await asyncio.wait_for(self.retriever.retrieve(query, scope), self.retrieval_timeout)
            if not isinstance(pack, dict) or not isinstance(pack.get('items'), list):
                raise CitationError('INVALID_EVIDENCE')
            if not pack['items']:
                from .retrieval_recovery import recovery_timed_out
                if recovery_timed_out(pack):
                    result.update(status='SYSTEM_UNAVAILABLE',reason_code='RECOVERY_TIMEOUT',
                        retrieval_trace=pack.get('retrieval_trace',[]),
                        message='Lượt tìm bổ sung đã hết thời gian chờ; chưa thể kết luận kho dữ liệu thiếu thông tin.')
                    return result
                result.update(status='NO_DATA', reason_code='NO_DATA', message='Chưa tìm thấy bằng chứng phù hợp trong corpus cho đúng mã, kỳ và chỉ tiêu này.')
                absent, available = await self._absent_from_corpus(scope)
                if absent:
                    # Not a missing row: the corpus has no reports of this company at all. Say which it has.
                    result.update(reason_code='COMPANY_NOT_IN_CORPUS',
                                  message=f"Kho tài liệu chưa có báo cáo của {', '.join(absent)}. "
                                          f"Hiện có báo cáo của {len(available)} mã: {', '.join(available)}.")
                return result
            prepare_evidence(pack)
            if scope.get('source_type') == 'BCTN':
                requested = [p for p in scope['periods'] if p != 'LATEST_AVAILABLE_PERIOD']
                if any(i.get('source_type') != 'BCTN' or i['locator'].get('symbol') not in scope['companies']
                       or not re.fullmatch(r'(?:19|20|21)\d{2}', str(i['locator'].get('reporting_year')))
                       or (requested and str(i['locator']['reporting_year']) not in requested) for i in pack['items']):
                    raise ReconstructionError('ANNUAL_SCOPE_MISMATCH', 'Annual evidence differs from requested scope')
                scope['periods'] = sorted({str(i['locator']['reporting_year']) for i in pack['items']})
        except TimeoutError:
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='RETRIEVAL_TIMEOUT', message='Tìm kiếm tạm thời quá thời gian chờ. Vui lòng thử lại.')
            return result
        except (CitationError, ReconstructionError) as exc:
            if exc.code in ('EMBEDDING_WARMING', 'EMBEDDING_INIT_FAILED'):
                result.update(status='SYSTEM_UNAVAILABLE', reason_code=exc.code,
                              message='Bộ tìm kiếm đang khởi tạo mô hình. Vui lòng thử lại sau ít phút.'
                              if exc.code == 'EMBEDDING_WARMING' else 'Chưa khởi tạo được mô hình tìm kiếm. Vui lòng kiểm tra trạng thái hệ thống.')
                return result
            result.update(status='INSUFFICIENT_EVIDENCE', reason_code=exc.code, message='Chưa xác minh được bằng chứng phù hợp; chưa thể trả lời.')
            return result
        except Exception:
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='RETRIEVAL_UNAVAILABLE', message='Dịch vụ tìm kiếm tạm thời chưa khả dụng. Vui lòng thử lại.')
            return result
        result.update(status='EVIDENCE_READY', reason_code='EVIDENCE_READY', query_id=pack['query_id'],
                      evidence_pack=pack, retrieval_backend=pack.get('retrieval_backend', 'dense'),
                      retrieval_trace=pack.get('retrieval_trace',[]),
                      message='Đã tìm được nguồn ứng viên có nội dung khớp hash.')
        return await complete_retrieval(query, result, provider=self.provider, limits=self.limits, budget=self.budget)

    async def _answer_conditional_assessment(self, assessment, today):
        from .conditional_assessment import attach_assessment,recover_source_facts
        if assessment['blocked'] and not self.ai_first:
            reason_code=assessment.get('block_reason') or 'ASSESSMENT_LIMIT'
            message=('FinMind không đưa ra khuyến nghị mua/bán cá nhân. Tôi có thể tổng hợp dữ kiện tài chính, '
                     'biến động giá lịch sử và rủi ro có nguồn của mã này nếu bạn muốn phân tích.'
                     if reason_code=='UNSUPPORTED_ADVICE'
                     else 'Tôi có thể đánh giá dữ kiện và rủi ro có điều kiện, chưa đưa mức phân bổ tiền, giá mục tiêu hoặc cam kết lợi nhuận.')
            return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                b1_decision='UNSUPPORTED',status='UNSUPPORTED',reason_code=reason_code,
                message=message,
                scope={'companies':assessment['companies']},evidence_pack=None,errors=[])
        if self.ai_first and not assessment['companies']:
            screened = await self._answer_screening('mã nào đang tăng trưởng', {})
            if screened is not None:
                return screened
        if len(assessment['companies'])!=1:
            return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                b1_decision='ASK_CLARIFICATION',status='ASK_CLARIFICATION',reason_code='ASSESSMENT_COMPANY_REQUIRED',
                message='Bạn muốn đánh giá mã cổ phiếu nào? Vui lòng chọn một mã trước.',
                scope={'companies':assessment['companies'],'_pending_assessment':assessment},evidence_pack=None,errors=[])
        symbol=assessment['companies'][0]
        # Reuse the established factual readers and citation gate. The user's
        # trade wording is not sent as a request to invent a recommendation.
        decision=analyze_live('Phân tích '+symbol,today=today)
        decision['scope']['_conditional_assessment']=True
        decision['scope']['_assessment_request']=copy.deepcopy(assessment)
        result=dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
            b1_decision=decision['decision'],status=decision['decision'],reason_code=decision['reason_code'],
            message=decision['message'],scope=decision['scope'],evidence_pack=None,errors=[])
        result=await self._answer_market('Phân tích '+symbol,result)
        result=recover_source_facts(result,assessment)
        return attach_assessment(result,assessment)

    async def _answer_content_question(self, question, scope):
        result=dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                    b1_decision='SEARCH',status='NO_DATA',reason_code='NO_CONTENT_EVIDENCE',
                    message='Chưa tìm thấy nội dung phù hợp với câu hỏi trong kho tài liệu đã nạp.',
                    scope=scope,evidence_pack=None,errors=[],clarification_options=[])
        try:
            pack=await asyncio.wait_for(self.retriever.retrieve(question,scope),self.retrieval_timeout)
            if not isinstance(pack,dict) or not isinstance(pack.get('items'),list):
                raise CitationError('INVALID_EVIDENCE')
            if not pack['items']:
                from .retrieval_recovery import recovery_timed_out
                if recovery_timed_out(pack):
                    result.update(status='SYSTEM_UNAVAILABLE',reason_code='RECOVERY_TIMEOUT',
                        retrieval_trace=pack.get('retrieval_trace',[]),
                        message='Lượt tìm bổ sung đã hết thời gian chờ; chưa thể kết luận kho dữ liệu thiếu thông tin.')
                return result
            prepare_evidence(pack)
        except TimeoutError:
            result.update(status='SYSTEM_UNAVAILABLE',reason_code='RETRIEVAL_TIMEOUT',
                          message='Tìm kiếm nội dung quá thời gian chờ. Vui lòng thử lại.')
            return result
        except (CitationError,ReconstructionError) as exc:
            result.update(status='INSUFFICIENT_EVIDENCE',reason_code=exc.code,
                          message='Chưa xác minh được nguồn để trả lời câu hỏi này.')
            return result
        except Exception:
            result.update(status='SYSTEM_UNAVAILABLE',reason_code='CONTENT_RETRIEVAL_UNAVAILABLE',
                          message='Dịch vụ tìm kiếm nội dung tạm thời chưa khả dụng. Vui lòng thử lại.')
            return result
        result.update(status='EVIDENCE_READY',reason_code='CONTENT_EVIDENCE_READY',
                      query_id=pack['query_id'],evidence_pack=pack,
                      retrieval_trace=pack.get('retrieval_trace',[]),
                      retrieval_backend=pack.get('retrieval_backend'),message='Đã tìm thấy nguồn ứng viên.')
        return await complete_retrieval(question,result,provider=self.provider,limits=self.limits,budget=self.budget)

    async def _answer_market(self, question, result, previous_result=None):
        if result['scope'].get('source_type') == 'NEWS':
            return await self._answer_stored_news(question, result['scope'])
        request=result['scope'].get('_market_request')or{}
        companies=result['scope'].get('companies')or[]
        if (self.prices is not None and result['scope'].get('source_type')=='PRICE'
                and request.get('kind')=='QUOTE' and request.get('day') and not request.get('current')
                and len(companies)==1):
            # A dated quote has one authoritative source, even when the user's
            # wording missed the analytics parser. Never switch price bases to
            # a cached/vendor quote for the same issuer and trading day.
            try:day=date.fromisoformat(request['day'])
            except ValueError:day=None
            if day is not None:
                priced=await self.prices.answer(f'Giá đóng cửa {companies[0]} ngày {day:%d/%m/%Y}')
                if priced is not None:
                    if priced.get('answering'):priced['answering']['budget']=self.budget.snapshot()
                    return priced
        if self.market is None:
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='MARKET_NOT_CONFIGURED',
                          message='Dịch vụ giá và tin mới chưa được kết nối. Vui lòng thử lại sau.')
            return result
        try:
            lookup = (self.market.lookup(result['scope'], previous_pack=(previous_result or {}).get('evidence_pack'))
                      if result['scope'].get('_article_urls') else self.market.lookup(result['scope']))
            market = await asyncio.wait_for(lookup, self.retrieval_timeout)
            pack = market.get('evidence_pack')
            if result['scope'].get('source_type')=='MARKET_ANALYSIS':
                from .stored_news import latest_news
                from ..b1_answering.evidence.bundle import bundle_packs
                requested=(result['scope'].get('_market_request') or {}).get('day')
                anchor=requested or datetime.now(timezone(timedelta(hours=7))).date().isoformat()
                news_scope=dict(companies=result['scope'].get('companies') or [],source_type='NEWS',
                    _market_request=dict(action='ANALYSIS',as_of=anchor))
                try:
                    news_pack=await asyncio.wait_for(latest_news(self.retriever,news_scope),min(self.retrieval_timeout,20))
                    if news_pack['items']:
                        prepare_evidence(news_pack)
                        pack=bundle_packs([pack,news_pack]) if pack and pack.get('items') else news_pack
                        market.update(status='EVIDENCE_READY',reason_code='STORED_MARKET_ANALYSIS_READY',evidence_pack=pack)
                        result['scope']['_analysis_news']=dict(as_of=anchor,
                            count=len({item['source_id'] for item in news_pack['items']}),window_days=30)
                    else:
                        result['scope']['_analysis_news']=dict(as_of=anchor,count=0,window_days=30)
                except Exception as exc:
                    market.setdefault('analysis_issues',{})['stored_news']=getattr(exc,'code','STORED_NEWS_UNAVAILABLE')
                    result['scope']['_analysis_news']=dict(as_of=anchor,count=0,window_days=30,error=True)
            evidence = prepare_evidence(pack) if pack else None
        except (TimeoutError, CitationError):
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='MARKET_LOOKUP_FAILED',
                          message='Chưa lấy được dữ liệu giá hoặc tin mới hợp lệ. Vui lòng thử lại sau.')
            return result
        result.update(market)
        if (market.get('status') == 'SYSTEM_UNAVAILABLE'
                and market.get('reason_code') == 'PRICE_UNAVAILABLE'
                and result['scope'].get('source_type') == 'PRICE'
                and self.prices is not None
                and hasattr(self.prices, 'latest_quote')
                and len(companies) == 1
                and request.get('action') != 'RANGE'):
            try:
                requested_day = date.fromisoformat(request['day']) if request.get('day') else None
            except ValueError:
                requested_day = None
            if self.intraday_reader is not None and request.get('current', True):
                try:
                    live_bar = await asyncio.wait_for(
                        self.intraday_reader(companies[0], today=requested_day),
                        timeout=min(self.retrieval_timeout, 8),
                    )
                except Exception:
                    live_bar = None
                if live_bar is not None and hasattr(self.prices, 'format_intraday_quote'):
                    intraday_reply = self.prices.format_intraday_quote(live_bar)
                    if intraday_reply.get('answering'):
                        intraday_reply['answering']['budget'] = self.budget.snapshot()
                    return intraday_reply
            stored_quote = await self.prices.latest_quote(companies[0], today=requested_day)
            if stored_quote is not None:
                if stored_quote.get('answering'):
                    stored_quote['answering']['budget'] = self.budget.snapshot()
                return stored_quote
        if market.get('analysis_issues'):
            result['scope']['_analysis_issues'] = copy.deepcopy(market['analysis_issues'])
        result['retrieval_backend'] = pack.get('retrieval_backend','shared_market_feed') if pack else 'shared_market_feed'
        source_type = result['scope']['source_type']
        result['presentation'] = {'sources': 'HIDDEN' if source_type == 'PRICE' else 'USED_LINKS'}
        if not evidence: return result
        result['query_id'] = pack['query_id']
        if market['status'] == 'PRICE_READY':
            item = next(iter(evidence.values()))
            result['scope']['_market_request']['anchor_day'] = item['snapshot']['trading_day']
            citation = {key: copy.deepcopy(item[key]) for key in (
                'evidence_id', 'source_id', 'chunk_id', 'source_sha256', 'content_sha256',
                'source_verified', 'source_type', 'title', 'locator')}
            citation['citation_number'] = 1
            result.update(status='EVIDENCE_READY', answering={
                'status': 'DRAFT_READY', 'reason_code': market['reason_code'], 'draft': market['draft'],
                'message': market['message'], 'claims': [], 'citations': [citation],
                'manifest': {'mode': 'B1', 'response_mode': 'MARKET_QUOTE',
                             'config_version': self.limits.version, 'retrieval_backend': 'shared_market_feed',
                             'components': {'gemini': False, 'citation_binding': True,
                                            'b3_evidence_gate': False, 'b3_answer_verification': False}},
                'budget': self.budget.snapshot(), 'trace': [{'event': 'shared_market_quote'}]})
            return result
        if (result['scope'].get('_market_request') or {}).get('action', 'LIST') == 'LIST':
            from .news_presentation import render_news_list
            citations = []
            for number, item in enumerate(evidence.values(), 1):
                citations.append({**{key: copy.deepcopy(item[key]) for key in (
                    'evidence_id', 'source_id', 'chunk_id', 'source_sha256', 'content_sha256',
                    'source_verified', 'source_type', 'title', 'locator')}, 'citation_number': number})
            result['presentation']['sources'] = 'LINKS'
            result['answering'] = {'status': 'DRAFT_READY', 'reason_code': 'NEWS_LIST',
                'draft': render_news_list(list(evidence.values()), stale=bool(market.get('freshness', {}).get('stale'))), 'claims': [], 'citations': citations,
                'manifest': {'mode': 'B1', 'response_mode': 'NEWS_LIST',
                             'components': {'gemini': False, 'b3_evidence_gate': False, 'b3_answer_verification': False}},
                'budget': self.budget.snapshot(), 'trace': [{'event': 'shared_news_listing'}]}
            return result
        out = await complete_retrieval(question, result, provider=self.provider, limits=self.limits, budget=self.budget)
        issues = market.get('analysis_issues') or {}
        if issues and out.get('answering', {}).get('status') == 'DRAFT_READY':
            names = {'price_trend':'chỉ báo giá/xu hướng','financial_health':'sức khỏe tài chính','stored_news':'tin tức đã nạp'}
            affected = ', '.join(names[k] for k in issues if k in names)
            cause = 'thiếu quyền đọc database' if 'DB_READ_PERMISSION_DENIED' in issues.values() else 'lỗi truy vấn dữ liệu'
            out['answering']['draft'] += f'\n\nChưa đọc được {affected} do {cause}. Đây là lỗi truy xuất, không phải kết luận kho không có dữ liệu.'
        if out.get('answering', {}).get('status') == 'DRAFT_READY':
            for item in evidence.values():
                published = item.get('snapshot', {}).get('published_at')
                if published:
                    formatted = datetime.fromisoformat(published).strftime('%d/%m/%Y')
                    out['answering']['draft'] = out['answering']['draft'].replace(published, formatted)
        # A financial question with no verified BCTC evidence must say so, not answer from price and news silently.
        if ((result['scope'].get('_market_request') or {}).get('focus') == 'FINANCIAL'
                and out.get('answering', {}).get('status') == 'DRAFT_READY'
                and not any(item.get('source_type') == 'FINANCIAL_HEALTH' for item in evidence.values())):
            out['answering']['draft'] += ('\n\nChưa có số liệu tài chính đã đối chiếu với BCTC gốc cho mã này; '
                                          'câu trả lời chỉ dựa trên giá và tin.')
        if market.get('freshness', {}).get('stale') and out.get('answering', {}).get('status') == 'DRAFT_READY':
            out['answering']['draft'] += '\n\nĐây là tin lưu gần nhất; lần lấy tin mới vừa thất bại.'
        request = result['scope'].get('_market_request') or {}
        from .investor_focus import FOCUS_LABEL
        if (result['scope'].get('source_type') == 'MARKET_ANALYSIS' and request.get('focus') in FOCUS_LABEL
                and out.get('answering', {}).get('status') == 'DRAFT_READY'):
            # Say which investing style shaped this analysis, so the user can see it and change it.
            label = FOCUS_LABEL[request['focus']]
            lead = (f'Phân tích theo hướng {label}, theo bạn đã nêu. '
                    'Muốn đổi, hãy nói “phân tích theo hướng ngắn hạn” hoặc “phân tích chung”.'
                    if request.get('focus_source') == 'STATED' else f'Phân tích theo hướng {label}, theo câu hỏi của bạn.')
            out['answering']['draft'] = lead + '\n\n' + out['answering']['draft']
        return out

    async def _answer_stored_news(self, question, scope):
        scope=copy.deepcopy(scope)
        if scope.get('_article_urls'):
            scope.setdefault('_market_request',{}).setdefault('query',question)
        from .stored_news import latest_news, render_stored_news
        result=dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
            b1_decision='SEARCH',status='NO_DATA',reason_code='NO_STORED_NEWS',scope=copy.deepcopy(scope),
            message='Chưa có tin phù hợp đã được thu thập và nạp vào kho dữ liệu. Cần cập nhật qua pipeline của dự án.',
            evidence_pack=None,errors=[],presentation=dict(sources='USED_LINKS'))
        try:
            pack=await asyncio.wait_for(latest_news(self.retriever,scope),self.retrieval_timeout)
        except Exception as exc:
            result.update(status='SYSTEM_UNAVAILABLE',reason_code=getattr(exc,'code','STORED_NEWS_UNAVAILABLE'),
                message='Chưa đọc hoặc xác minh được tin trong kho dữ liệu. Không tự lấy tin ngoài để thay thế.')
            return result
        if not pack['items']: return result
        result.update(status='EVIDENCE_READY',reason_code='STORED_NEWS_READY',query_id=pack['query_id'],
            evidence_pack=pack,retrieval_backend='stored_news_corpus')
        if scope.get('_market_request',{}).get('action','LIST') != 'LIST':
            from .article_followup import selected_article_scope
            result['scope']=selected_article_scope(result['scope'],pack)
            answer=await complete_retrieval(question,result,provider=self.provider,limits=self.limits,budget=self.budget)
            answering=answer.get('answering') or {}
            if (answering.get('status')=='DRAFT_READY'
                    or scope.get('_article_urls')
                    or scope.get('_market_request',{}).get('action')!='SUMMARY'
                    or answering.get('reason_code') in ('REQUESTED_PERIOD_NOT_IN_SOURCE','NOT_STATED_IN_SOURCE')):
                return answer
            # Safe fallback for multi-article summary when AI is unavailable/unverified:
            # deduplicate to one primary chunk per article instead of failing or repeating chunks.
            seen_docs, unique_items = set(), []
            for item in pack['items']:
                doc_id = item.get('source_id') or item.get('evidence_id')
                if doc_id not in seen_docs:
                    seen_docs.add(doc_id)
                    unique_items.append(item)
            citations=[{**{key:copy.deepcopy(item[key]) for key in ('evidence_id','source_id','chunk_id',
                'source_sha256','content_sha256','source_verified','source_type','title','locator','source_url') if key in item},'citation_number':number}
                for number,item in enumerate(unique_items,1)]
            result['answering']=dict(status='DRAFT_READY',reason_code='STORED_NEWS_SUMMARY_FALLBACK',
                draft=render_stored_news(unique_items),claims=[],citations=citations,
                cautions=['Chưa hoàn tất tóm tắt bằng AI; hiển thị trích đoạn nguyên văn từ các bài đã nạp trong kho dữ liệu.'],
                manifest=dict(mode='B1',response_mode='NEWS_LIST',components=dict(gemini=False,citation_binding=True)),
                budget=self.budget.snapshot(),
                trace=[dict(event='stored_news_summary_fallback',generation_failure=answering.get('reason_code'))])
            return result
        citations=[{**{key:copy.deepcopy(item[key]) for key in ('evidence_id','source_id','chunk_id',
            'source_sha256','content_sha256','source_verified','source_type','title','locator','source_url') if key in item},'citation_number':number}
            for number,item in enumerate(pack['items'],1)]
        result['answering']=dict(status='DRAFT_READY',reason_code='STORED_NEWS_LIST',
            draft=render_stored_news(pack['items']),claims=[],citations=citations,
            cautions=['Tin lấy từ dữ liệu đã nạp; bài mới nhất trong kết quả đăng ngày '
                + max(datetime.fromisoformat(item['stored_news']['published_at']) for item in pack['items']).strftime('%d/%m/%Y')
                + ', không phải tin được cập nhật trực tiếp lúc hỏi.'],
            manifest=dict(mode='B1',response_mode='NEWS_LIST',components=dict(gemini=False,citation_binding=True)),
            budget=self.budget.snapshot(),trace=[dict(event='stored_news_listing')])
        return result


_EN_NUMBER = re.compile(r'(?<![\d.,])\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?(?![\d,])|(?<![\d.,])\d{1,3},\d{3}\.\d+(?![\d])')


def vietnamese_numbers(text):
    """Show 13,788,503.46 as 13.788.503,46. Only unambiguous thousands groupings are touched."""
    return _EN_NUMBER.sub(lambda m: m.group(0).translate({44: 46, 46: 44}), text)


def render_live_response(result):
    answering = result.get('answering') or {}
    if answering.get('status') == 'DRAFT_READY':
        if (answering.get('manifest') or {}).get('response_mode') in ('PRICE_ANALYTICS', 'MARKET_QUOTE', 'NEWS_LIST', 'COMPOUND', 'AI_ANALYST'):
            return answering['draft']
        return vietnamese_numbers(answering['draft'])
    if (answering.get('reason_code') == 'NOT_STATED_IN_SOURCE'
            and (result.get('hybrid_router') or {}).get('route') in ('GRAPH', 'BOTH')):
        return ('Dữ liệu quan hệ và tài liệu hiện có chưa ghi nhận thông tin này. '
                'Có thể công ty không có thông tin đó hoặc dữ liệu chưa được cập nhật; mình không suy đoán.')
    if answering.get('reason_code') in ('REQUESTED_PERIOD_NOT_IN_SOURCE', 'NOT_STATED_IN_SOURCE'):
        return answering['message']
    if result.get('status') != 'EVIDENCE_READY':
        return result['message']
    if answering.get('reason_code') == 'PROVIDER_NOT_CONFIGURED':
        return 'Đã tìm thấy nguồn phù hợp. Chưa cấu hình Gemini để diễn đạt câu trả lời; mở phần nguồn bên dưới để xem chỉ tiêu.'
    if answering.get('status') == 'INSUFFICIENT_EVIDENCE':
        return 'Đã tìm thấy tài liệu nhưng chưa xác minh được câu trả lời. Mở nguồn bên dưới để kiểm tra hoặc thử hỏi lại.'
    return 'Đã tìm thấy tài liệu nhưng dịch vụ tạo câu trả lời đang tạm thời không khả dụng. Vui lòng thử lại sau.'
