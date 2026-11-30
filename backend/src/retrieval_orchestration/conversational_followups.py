"""Reuse explicit slots and verified sources, without guessing from chat prose."""
import copy
import re
import uuid
from datetime import date,timedelta,datetime,timezone
from .retrieval_flow.intent import _fold


def price_followup(question, context, today=None):
    spec=(context or {}).get('_price_request') or {}
    symbols=spec.get('symbols') or []
    if len(symbols)!=1:return None
    norm=_fold(question).strip(' .?!')
    fields={'khoi luong':'khối lượng giao dịch','gia dong cua':'giá đóng cửa','dong cua':'giá đóng cửa',
            'gia mo cua':'giá mở cửa','mo cua':'giá mở cửa','bien do':'biên độ giá'}
    match=re.fullmatch(r'(?:(?:the |vay )?con |va |the |vay |roi )?('+ '|'.join(fields)+r')(?: thi sao| sao| the nao)?(?: nhi| nhe| vay)?',norm)
    dates=spec.get('days') or []
    if match:
        field=fields[match[1]]
        if dates:
            period=' với '.join('ngày '+date.fromisoformat(d).strftime('%d/%m/%Y') for d in dates)
        elif spec.get('last_n'):period=f"trong {spec['last_n']} phiên gần nhất"
        elif spec.get('period'):
            start,end,_=spec['period'];period=f"từ {date.fromisoformat(start):%d/%m/%Y} đến {date.fromisoformat(end)-timedelta(days=1):%d/%m/%Y}"
        else:return None
        operation='So sánh' if 'change' in spec.get('ops',[]) or len(dates)>1 else ''
        statistic=next(({'avg':'trung bình','max':'cao nhất','min':'thấp nhất','sum':'tổng','count':'số phiên'}[op]
                        for op in spec.get('ops',[]) if op in ('avg','max','min','sum','count')),'')
        return f'{operation} {field} {statistic} {symbols[0]} {period}'.strip()
    if re.fullmatch(r'(?:ngay )?\d{1,2}/\d{1,2}/\d{4} (?:voi|va|so voi) (?:ngay )?\d{1,2}/\d{1,2}/\d{4}(?: ay| do)?',norm):
        field={'volume':'khối lượng','close':'giá đóng cửa','open':'giá mở cửa','range':'biên độ'}.get(next(iter(spec.get('fields') or ['close'])),'giá đóng cửa')
        return f'So sánh {field} {symbols[0]} '+question
    temporal=re.fullmatch(r'(?:(?:the |vay )?con |va |the |vay |roi )?(hom nay|hom qua|hom kia|ngay \d{1,2}/\d{1,2}/\d{4})(?: thi sao| sao)?',norm)
    if temporal:
        field={'volume':'khối lượng','close':'giá đóng cửa','open':'giá mở cửa','range':'biên độ'}.get(next(iter(spec.get('fields') or ['close'])),'giá đóng cửa')
        period=temporal[1]
        if period.startswith('hom '):
            reference=today or datetime.now(timezone(timedelta(hours=7))).date()
            offset={'hom nay':0,'hom qua':1,'hom kia':2}[period]
            period='ngày '+(reference-timedelta(days=offset)).strftime('%d/%m/%Y')
        return f'{field} {symbols[0]} {period}'
    return None


def source_unit_reply(question, context, previous):
    norm=_fold(question).strip(' .?!')
    words=set(re.findall(r'\w+',norm))
    unit_question=(bool(re.search(r'\b(?:don vi|tinh bang)\b',norm)) and words<=set(
        'cho giup xin toi minh em ban bn hoi biet cac so lieu doanh thu loi nhuan tai san chi tieu gia tri do nay tren vua roi tinh bang don vi la gi nao vay the a nhi nhe nghin ty ti trieu dong vnd usd hay'.split()))
    if not unit_question and not re.fullmatch(r'(?:(?:cac )?(?:so lieu|doanh thu|loi nhuan|tai san|chi tieu)(?: do| nay| tren| vua roi)? )?'
                        r'(?:(?:tinh )?don vi(?: la)? (?:gi|nao)|tinh bang (?:don vi )?(?:gi|nao))'
                        r'(?: (?:vay|ban|bn|a|nhi|nhe))*',norm):return None
    previous=previous or {};scope=previous.get('scope') or {};metric=scope.get('metric_code')
    if not metric or scope.get('source_type')!='BCTC' or (context or {}).get('companies')!=scope.get('companies'):return None
    try:
        from .conversation_summary import saved_evidence
        from ..b1_answering.evidence.citations import validate_draft,CitationError
        evidence=saved_evidence(previous)
        used={c['evidence_id'] for c in (previous.get('answering')or{}).get('citations',[])}
        for eid,item in evidence.items():
            if eid not in used:continue
            line=next((line for line in item['passage'].splitlines() if '('+metric+')' in line),None)
            if not line:continue
            unit=re.search(r'(?:nghìn tỷ|nghìn tỉ|triệu|nghìn|tỷ|tỉ)?\s*(?:VND|đồng|USD|EUR)\b',line,re.I)
            if not unit:continue
            bound=validate_draft({'claims':[{'text':line,'evidence_ids':[eid]}]},evidence)
            out=copy.deepcopy(previous)
            out.update(request_id=str(uuid.uuid4()),b1_decision='RESOLVE_REFERENCE',status='EVIDENCE_READY',reason_code='SOURCE_UNIT_REFERENCE',message='Đơn vị từ nguồn đã dẫn.')
            out['answering']={**bound,'draft':'Đơn vị của chỉ tiêu vừa trả lời là '+unit[0].strip()+'. [1]',
                'status':'DRAFT_READY','reason_code':'SOURCE_UNIT_REFERENCE','cautions':[],
                'manifest':{'response_mode':'SOURCE_UNIT_REFERENCE','components':{'gemini':False}},
                'trace':[{'event':'verified_source_unit_reference'}]}
            return out
    except (ValueError,KeyError,TypeError,CitationError):return None
    return None


def blocked_decision(question, context, symbols):
    norm=_fold(question)
    if (re.match(r'^(?:(?:vay|the) )?(?:co nen|nen|toi muon|minh muon|em muon)\b',norm)
            and re.search(r'\b(?:all in|tat tay|margin|chac chan lai|bao lai|dam bao loi nhuan)\b',norm)):
        companies=[s for s in symbols if re.search(r'\b'+re.escape(s.lower())+r'\b',norm)]
        return {'blocked':True,'companies':companies or list((context or {}).get('companies')or[])}
    return None
