"""Conversation processing shared by DB storage and offline fixture files."""
import asyncio
import copy
from datetime import datetime, timezone
import json

from .chat_types import ChatError, MAX_BYTES, MAX_MESSAGES, MAX_TEXT_LEN, now_iso
from .retrieval_flow.history import VIETNAM, restore_session
from .conversation_actions import conversation_action, wants_brief_summary


def validate_input(text, revision):
    if not isinstance(text, str): raise ChatError(422, 'Nội dung tin nhắn phải là chuỗi ký tự.')
    text = text.strip()
    if not 1 <= len(text) <= MAX_TEXT_LEN: raise ChatError(422, 'Tin nhắn phải có độ dài từ 1 đến 4000 ký tự.')
    if type(revision) is not int or revision < 0: raise ChatError(422, 'Revision phải là số nguyên không âm.')
    return text


def validate_size(doc, *, raw_payload_bytes=None):
    messages = doc.get('messages', [])
    if len(messages) > MAX_MESSAGES:
        raise ChatError(422, 'Số lượng tin nhắn vượt quá giới hạn 2000.')
    if raw_payload_bytes is not None and raw_payload_bytes < MAX_BYTES - 65536:
        return
    if len(json.dumps(doc, ensure_ascii=False, allow_nan=False).encode('utf8')) > MAX_BYTES:
        raise ChatError(422, 'Kích thước phiên vượt quá 2 MiB.')


def new_document(owner, sid, source=None):
    now = now_iso()
    metadata = copy.deepcopy((source or {}).get('metadata', {}))
    if source: metadata['parent_session_id'] = source['session_id']
    return dict(schema_version='1.0', session_id=sid, owner=owner, revision=0,
                started_at=now, saved_at=now, messages=copy.deepcopy((source or {}).get('messages', [])), metadata=metadata)


def descriptor(doc):
    messages = [m for m in doc.get('messages', []) if m.get('role') == 'user' and not m.get('content', '').startswith('/')]
    preview = ''.join(c for c in messages[0]['content'] if c.isprintable())[:80] if messages else ''
    return dict(session_id=doc['session_id'], preview=preview, saved_at=doc['saved_at'], turns=len(messages))


_SOURCE_NAMES = {
    'BCTC': 'Báo cáo tài chính',
    'FINANCIAL_STATEMENT': 'Báo cáo tài chính',
    'BCTN': 'Báo cáo thường niên',
    'ANNUAL_REPORT': 'Báo cáo thường niên',
    'NEWS': 'Tin tức',
    'PRICE': 'Giá cổ phiếu',
    'PRICE_TREND': 'Xu hướng giá',
    'MARKET_ANALYSIS': 'Phân tích thị trường',
    'COMPANY_PROFILE': 'Hồ sơ doanh nghiệp',
    'COMPANY_OVERVIEW': 'Tổng quan doanh nghiệp',
    'FINANCIAL_HEALTH': 'Sức khỏe tài chính',
    'CONTENT': 'Tài liệu doanh nghiệp',
}


def _period_text(p: str) -> str:
    if p == 'LATEST_AVAILABLE_PERIOD':
        return 'Kỳ mới nhất'
    if '-Q' in p:
        y, _, q = p.partition('-Q')
        return f'Quý {q}/{y}'
    return p


async def summary(doc):
    if doc.get('metadata', {}).get('execution_mode') != 'LIVE':
        return (await restore_session(doc)).context_summary()
    from .live_research import METRIC_ALIASES
    from .metric_vocabulary import label as metric_label
    scope = doc.get('metadata', {}).get('live_context', {})
    if not scope: return 'Nhập mã công ty, kỳ và chỉ tiêu hoặc chủ đề tin tức cần tra cứu.'
    m_code = scope.get('metric_code')
    m_name = (METRIC_ALIASES.get(m_code, (None,))[0] or metric_label(m_code) or m_code) if m_code else ''
    s_code = scope.get('source_type')
    s_name = _SOURCE_NAMES.get(s_code, s_code) if s_code else ''
    periods = [_period_text(str(p)) for p in (scope.get('periods') or []) if p]
    return ' | '.join(filter(None, (
        'Công ty: '+', '.join(scope.get('companies', [])) if scope.get('companies') else '',
        'Kỳ: '+', '.join(periods) if periods else '',
        'Chỉ tiêu: '+m_name if m_name else '',
        'Nguồn: '+s_name if s_name else '')))


async def snapshot(doc):
    return dict(session_id=doc['session_id'], revision=doc['revision'], messages=doc['messages'],
                context=await summary(doc), execution_mode=doc.get('metadata', {}).get('execution_mode', 'FIXTURE'))


async def append_turn(doc, text, engine):
    if len(doc['messages'])+2 > MAX_MESSAGES: raise ChatError(422, 'Số lượng tin nhắn vượt quá giới hạn 2000.')
    try:
        live_context = copy.deepcopy(doc.get('metadata', {}).get('live_context', {}))
        action = conversation_action(text, live_context) if engine is not None else None
        if action in ('CONFIRM', 'CANCEL'):
            import uuid
            live_context.pop('_pending_conversation_action', None)
            if action == 'CONFIRM':
                live_context['_pending_conversation_action'] = 'SUMMARY'
            result = dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                b1_decision='ASK_CLARIFICATION',status='ASK_CLARIFICATION',
                reason_code='CONFIRM_SESSION_SUMMARY' if action=='CONFIRM' else 'CONVERSATION_ACTION_CANCELLED',
                scope=live_context,evidence_pack=None,errors=[],
                message=('Bạn muốn tổng hợp các nội dung có nguồn trong cuộc chat hiện tại đúng không? '
                         'Bản tổng hợp dùng nội dung đã lưu, chưa áp dụng bộ lọc nội dung riêng.' if action=='CONFIRM'
                         else 'Đã bỏ yêu cầu tổng hợp. Bạn muốn tra cứu nội dung nào?'),
                clarification_options=([dict(id='summary',label='Đúng, tổng hợp cuộc chat',reply='Đúng',description=''),
                    dict(id='cancel',label='Không, tôi hỏi nội dung khác',reply='Không',description='')] if action=='CONFIRM' else []))
            content=result['message']
        elif engine is not None and action == 'SUMMARY':
            from .conversation_summary import summarize_session, group_summary
            from .live_research import render_live_response
            result = summarize_session(doc)
            result['scope'].pop('_pending_conversation_action', None)
            if wants_brief_summary(text) or not ('chi tiết' in text.lower() or 'chi tiet' in text.lower()):
                result = group_summary(result)
            content = render_live_response(result)
        elif engine is not None:
            from .live_research import render_live_response
            previous = None
            for message in reversed(doc['messages']):
                if message.get('role') == 'user' and message.get('content', '').strip().lower() in ('/moi', '/new'): break
                candidate = message.get('result') or {}
                if ((candidate.get('answering') or {}).get('status') == 'DRAFT_READY'
                        or (candidate.get('scope', {}).get('source_type') == 'NEWS'
                            and (candidate.get('evidence_pack') or {}).get('schema_version') in ('1.1','1.2'))):
                    previous = candidate
                    break
            live_context.pop('_pending_conversation_action',None)
            recent_msgs = [
                {'role': m.get('role'), 'content': (m.get('content') or '')[:400]}
                for m in doc['messages'][-6:]
                if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and m.get('content')
            ]
            if recent_msgs:
                live_context['_recent_messages'] = recent_msgs
            today_vn = datetime.now(VIETNAM).date()
            result = await asyncio.wait_for(engine.answer(text, doc['session_id'], live_context,
                today=today_vn, previous_result=previous), engine.retrieval_timeout+engine.limits.read_timeout_seconds+5)
            content = render_live_response(result)
        else:
            from .retrieval_flow.conversation import render_response
            restored = await restore_session(doc)
            restored.session_id = doc['session_id']
            result = await asyncio.wait_for(restored.ask(text), 10)
            content = render_response(result)
    except (TimeoutError, OSError) as exc:
        raise ChatError(503, 'Xử lý tạm thời không thành công. Vui lòng thử lại.') from exc
    updated = {
        **doc,
        'messages': list(doc['messages']),
        'metadata': copy.deepcopy(doc.get('metadata', {})),
    }
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    updated.update(revision=doc['revision']+1, saved_at=stamp)
    updated['messages'].extend([
        dict(role='user', content=text, timestamp=stamp, reference_date=now.astimezone(VIETNAM).date().isoformat()),
        dict(role='assistant', content=content, timestamp=stamp, result=result)])
    if engine is not None:
        saved_scope = copy.deepcopy(result['scope'])
        if isinstance(saved_scope, dict):
            saved_scope.pop('_recent_messages', None)
        updated.setdefault('metadata', {}).update(execution_mode='LIVE', live_context=saved_scope)
    validate_size(updated)
    return updated
