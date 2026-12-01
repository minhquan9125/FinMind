"""A missing annual-report year is a metadata finding, not a retrieval timeout."""
import copy
import re
import uuid
from .retrieval_flow.intent import _fold


def annual_year_followup(question,context):
    context=context or {}
    if (context.get('source_type')!='BCTN' or len(context.get('companies') or [])!=1
            or len(context.get('periods') or [])!=1):return None
    norm=_fold(question).strip(' .?!')
    match=re.fullmatch(r'(?:(?:the|vay)(?: con)? |con )?(?:nam )?((?:19|20|21)\d{2})'
                       r'(?: thi sao| sao| thi the nao)?(?: nhi| nhe| vay| a)?',norm)
    previous=context.get('_annual_question') or context.get('_last_question')
    if not match or not isinstance(previous,str) or re.search(r'https?://',previous):return None
    years=set(re.findall(r'\b(?:19|20|21)\d{2}\b',previous))
    if len(years)!=1 or years!=set(context['periods']):return None
    return re.sub(r'\b'+next(iter(years))+r'\b',match[1],previous)


def explicit_annual_scope(decision):
    scope=decision.get('scope') or {}
    companies=scope.get('companies') or []
    periods=scope.get('periods') or []
    if (decision.get('decision')=='SEARCH' and scope.get('source_type')=='BCTN'
            and len(companies)==1 and len(periods)==1
            and re.fullmatch(r'(?:19|20|21)\d{2}',str(periods[0]))):
        return scope
    return None


def availability_result(scope,inventory=None,*,failure=None):
    bound=copy.deepcopy(scope)
    if failure is not None:
        if failure not in ('REPORT_AVAILABILITY_TIMEOUT','REPORT_AVAILABILITY_UNAVAILABLE'):
            raise ValueError('Invalid availability failure')
        status='SYSTEM_UNAVAILABLE';code=failure
        message='Chưa kiểm tra được danh mục báo cáo do gián đoạn kết nối. Vui lòng thử lại; chưa thể kết luận báo cáo bị thiếu.'
    else:
        # Only an authoritative, version-bound catalogue can establish absence.
        uuid.UUID(inventory['corpus_version_id']);uuid.UUID(inventory['index_version_id'])
        company=scope['companies'][0];year=scope['periods'][0]
        years=inventory['years_by_company'][company]
        if not isinstance(years,list) or any(not isinstance(y,str) or not re.fullmatch(r'(?:19|20|21)\d{2}',y) for y in years):
            raise ValueError('Invalid annual-report catalogue')
        if year in years:return None
        status='NO_DATA';code='REPORT_YEAR_NOT_IN_CORPUS'
        available=', '.join(sorted(set(years),reverse=True))
        message=f'Corpus đang phục vụ chưa có báo cáo thường niên {company} năm {year}.'
        message+=f' Các năm hiện có: {available}.' if available else f' Chưa có báo cáo thường niên của {company} trong corpus này.'
        bound['_report_availability']={'corpus_version_id':inventory['corpus_version_id'],
            'index_version_id':inventory['index_version_id'],'available_years':years}
    return dict(request_id=str(uuid.uuid4()),query_id=None,execution_mode='LIVE',
                b1_decision='SEARCH',status=status,reason_code=code,message=message,scope=bound,
                evidence_pack=None,errors=[],clarification=None,clarification_options=[],
                retrieval_backend='corpus_report_metadata')
