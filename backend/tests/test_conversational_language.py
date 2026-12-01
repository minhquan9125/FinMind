"""Stateless language contracts; integration checks use the real main PostgreSQL API."""
from datetime import date
import pytest
from src.retrieval_orchestration.input_normalization import normalize_user_text
from src.retrieval_orchestration.retrieval_flow.intent import _fold
from src.retrieval_orchestration.price_analytics import parse
from src.retrieval_orchestration.conversation_actions import conversation_action
from src.retrieval_orchestration.conversational_followups import price_followup,blocked_decision


@pytest.mark.parametrize('question,phrase',[
 ('TTS HN VCB 2025 bn?','tong tai san hop nhat'),
 ('DTT HN FPT năm 2024','doanh thu thuan hop nhat'),
 ('tổng ts hợp nhất BID năm 2025','tong tai san hop nhat'),
 ('dt thuần hợp nhất CMG 2025','doanh thu thuan hop nhat'),
 ('CT HĐQT VCB theo BC 2025 là ai?','chu tich hoi dong quan tri'),
 ('list các cty con của FPT','cong ty con'),
 ('giá đc TB FPT 5 phiên gần nhất bn?','gia dong cua trung binh'),
 ('avg close vcb 10 phiên gần nhất','trung binh dong cua'),
 ('khoi luong giao dich fpt ngay 26/11/2026','khoi luong giao dich'),
 ('bai fpt hop tac doi tac nhat noi gi','bài'),
])
def test_semantic_language_aliases(question,phrase):
    value=normalize_user_text(question)
    assert phrase in (value if phrase=='bài' else _fold(value))
    assert normalize_user_text(value)==value


@pytest.mark.parametrize('question',[
 'Giá cổ phiếu DTT ngày 26/11/2026',
 'So sánh mã TTS với FPT',
 'Thông tin mã DTT và VCB',
])
def test_explicit_tickers_are_not_financial_abbreviations(question):
    normalized=normalize_user_text(question)
    expected='DTT' if 'DTT' in question else 'TTS'
    assert expected in normalized


def test_identifiers_numbers_geography_and_unknown_names_are_preserved():
    url='https://example.org/bai-viet/TTS?field=avg&date=2026-11-26'
    text=normalize_user_text('Tóm tắt bài '+url)
    assert url in text
    assert 'ha noi' in _fold(normalize_user_text('Doanh thu FPT tại HN năm 2025'))
    assert 'Bãi Cháy' in normalize_user_text('Bài FPT ở Bãi Cháy')
    assert 'skydrvie' in normalize_user_text('Bài FPT hợp tác SkyDrvie').lower()
    assert '26/11/2026' in normalize_user_text('  giá   đc FPT ngày 26/11/2026  ')


@pytest.mark.parametrize('text',['nguồn đâu bn?','cho mình xem nguồn với','nguồn đi','trích dẫn ở đâu bạn'])
def test_source_commands_and_greetings(text):
    assert normalize_user_text(text)=='Xem nguồn'


@pytest.mark.parametrize('text',['chào bn','hi bạn ơi','hello ad'])
def test_social_greetings(text):
    assert normalize_user_text(text)=='Xin chào'


@pytest.mark.parametrize('text,symbol',[
 ('bạn ơi VCB kinh doanh gì vậy?','VCB'),
 ('cho mình hỏi FPT làm gì vậy bạn','FPT'),
 ('Vietcombank làm gì vậy?','VCB'),
])
def test_company_business_paraphrases(text,symbol):
    assert normalize_user_text(text)=='Thông tin công ty '+symbol


@pytest.mark.parametrize('text',[
 'tóm tắt giúp mik tin FPT về bán dẫn',
 'tóm tắt bài https://example.org/missing',
])
def test_article_summaries_do_not_summarize_the_conversation(text):
    assert conversation_action(text) is None


def test_existing_chat_summary_contract_is_retained():
    assert conversation_action('Tóm tắt cuộc chat')=='SUMMARY'
    assert conversation_action('Tóm tắt')=='CONFIRM'
    assert conversation_action('Tóm tắt ngắn gọn đi',{'source_type':'NEWS'}) is None


@pytest.mark.parametrize('text',[
 'gia dong cua trung binh fpt 5 phien gan nhat',
 'avg close fpt 5 phiên gần nhất bn vậy',
 'lấy giá chốt phiên fpt trung bình 5 phiên mới nhất giúp mình',
 'giá đóng cửa trung bìn FPT 5 phiên gần nhât?',
])
def test_price_paraphrases_reach_the_same_operation(text):
    spec=parse(normalize_user_text(text),{'FPT','VCB'},date(2026,11,29))
    assert spec and spec['symbols']==['FPT'] and spec['ops']==['avg']
    assert spec['fields']==['close'] and spec['last_n']==5


def test_price_followup_keeps_dates_and_operation_without_guessing_an_issuer():
    context={'_price_request':{'symbols':['FPT'],'days':['2026-11-20','2026-11-26'],
              'fields':['close'],'ops':['change'],'period':None,'last_n':None}}
    rewritten=price_followup('còn khối lượng thì sao',context)
    spec=parse(rewritten,{'FPT','VCB'},date(2026,11,29))
    assert spec['fields']==['volume'] and len(spec['days'])==2
    assert price_followup('còn khối lượng thì sao',{}) is None
    assert price_followup('còn giá VCB?',context) is None


def test_blocked_trade_decision_does_not_intercept_fact_questions():
    assert blocked_decision('có nên all in FPT bằng margin để chắc chắn lãi ko?',None,{'FPT'})
    assert blocked_decision('Theo bài báo FPT có chính sách margin gì?',None,{'FPT'}) is None


def test_article_reading_and_polite_summary_keep_the_article_route():
    from src.retrieval_orchestration.market_dialogue import article_content_request,article_query
    assert article_content_request('mình thấy tin VCB hợp tác đối tác Nhật, kể rõ hơn với',date(2026,11,29))
    assert article_query('tóm tắt giúp mình tin FPT SkyDrive xe bay Quảng Ninh đi')
    assert article_content_request('VCB có những đối tác nào?',date(2026,11,29)) is None


def test_company_correction_after_metric_clarification_retains_metric_and_year():
    from src.retrieval_orchestration.conversation_actions import company_switch_question
    context={'companies':['FPT'],'source_type':'BCTC','metric_code':'TOTAL_ASSETS',
             'periods':['2025'],'_last_question':'FPT'}
    query=company_switch_question('ko, là VCB',context)
    assert query and 'VCB' in query and '2025' in query and 'tài sản' in query
    assert company_switch_question('không phải VCB',context) is None


def test_company_switch_after_detail_uses_the_expanded_report_subject():
    from src.retrieval_orchestration.conversation_actions import company_switch_question
    context={'companies':['VCB'],'source_type':'BCTN','periods':['2025'],
             '_last_question':'Chi tiết hơn',
             '_annual_question':'Theo BCTN mới nhất của VCB, mô tả hoạt động kinh doanh và dịch vụ chính.'}
    question=company_switch_question('thế còn FPT?',context)
    assert question and 'FPT' in question and 'kinh doanh' in question and 'VCB' not in question
    assert company_switch_question('FPT có những công ty con nào?',context) is None
