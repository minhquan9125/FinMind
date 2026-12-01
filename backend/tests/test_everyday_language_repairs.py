"""Everyday wording repairs added 2026-11-29: typo terms, English bar fields, KLGD, roles, business line."""
import pytest

from src.retrieval_orchestration.conversational_normalization import repair_domain_typos, _one_edit
from src.retrieval_orchestration.input_normalization import normalize_user_text
from src.retrieval_orchestration.retrieval_flow.intent import _fold


@pytest.mark.parametrize('text,expected', [
    ('giá đóng cửa trung bìh VCB 5 phiên', 'trung binh'),
    ('doanh thu thuầ hợp nhất FPT năm 2024', 'doanh thu thuan hop nhat'),
    ('tổng tài sảnn FPT 2024', 'tong tai san'),
    ('chủ tịck HĐQT FPT', 'chu tich'),
    ('giá cao nhứt FPT', 'cao nhat'),
])
def test_one_character_typo_in_domain_term_is_repaired(text, expected):
    assert expected in _fold(repair_domain_typos(text, {'FPT', 'VCB'}))


@pytest.mark.parametrize('text', [
    'tại sao FPT tăng giá',          # valid syllable: never "tài sản"
    'giá FPT gần nhau không',         # "nhau" is a word
    'mã TTS năm 2025',                # tickers and numbers untouched
    'https://fireant.vn/bai-viet/trung-bih/1',
])
def test_valid_words_and_identifiers_are_not_rewritten(text):
    assert repair_domain_typos(text, {'FPT', 'TTS'}) == text


def test_one_edit():
    assert _one_edit('bih', 'binh') and _one_edit('thua', 'thuan') and _one_edit('tick', 'tich')
    assert not _one_edit('sao', 'san ') and not _one_edit('abc', 'abc') and not _one_edit('ab', 'abcd')


@pytest.mark.parametrize('text,expected', [
    ('KLGD BID 25/11/2026?', 'khoi luong giao dich bid'),
    ('vol bid 25/11/2026 bn cp z', 'khoi luong giao dich bid'),
    ('high fpt 25/11/2026 nhiu z', 'gia cao nhat fpt'),
    ('low vcb 26/11/2026', 'gia thap nhat vcb'),
    ('phiên 25/11/2026 mã bid khớp được bao nhiêu cổ phiếu vậy', 'khoi luong giao dich bao nhieu co phieu'),
])
def test_price_shorthand(text, expected):
    assert expected in _fold(normalize_user_text(text))


@pytest.mark.parametrize('text', ['FPT có rủi ro high không', 'vol của thị trường thế nào', 'open banking là gì'])
def test_english_bar_words_need_a_trading_date(text):
    assert 'gia cao nhat' not in _fold(normalize_user_text(text))
    assert 'khoi luong' not in _fold(normalize_user_text(text))
    assert 'mo cua' not in _fold(normalize_user_text(text))


@pytest.mark.parametrize('text,symbol', [
    ('báo cáo năm 2025 thì ai đang làm chủ tịch vcb vậy bạn', 'VCB'),
    ('chairman vcb theo bc 2025 là ai z', 'VCB'),
])
def test_role_wording(text, symbol):
    assert normalize_user_text(text) == f'Ai là Chủ tịch hội đồng quản trị {symbol} theo báo cáo năm 2025?'


@pytest.mark.parametrize('text,symbol', [
    ('Vietcombank hoạt động trong lĩnh vực kinh doanh nào?', 'VCB'),
    ('VCB KD lĩnh vực gì?', 'VCB'),
    ('vcb là công ty làm về cái gì vậy bạn', 'VCB'),
    ('vcb business là gì z ad', 'VCB'),
    ('fpt hoạt động kinh doanh lĩnh vực gì', 'FPT'),
])
def test_business_line_wording(text, symbol):
    assert normalize_user_text(text) == 'Thông tin công ty ' + symbol


@pytest.mark.parametrize('text', [
    'FPT kinh doanh lãi bao nhiêu năm 2025',
    'lĩnh vực kinh doanh nào của FPT tăng trưởng nhanh nhất',
    'ngân hàng nào làm về cái gì tốt nhất',
])
def test_business_pattern_needs_the_whole_question(text):
    assert not normalize_user_text(text).startswith('Thông tin công ty')


@pytest.mark.parametrize('text,expected', [
    ('phiên 26/11/2026 vcb xuống thấp nhất là bao nhiêu thế', 'gia thap nhat'),
    ('vcb lên cao nhất bao nhiêu phiên 26/11/2026', 'gia cao nhat'),
])
def test_moved_to_low_or_high_on_a_trading_date(text, expected):
    assert expected in _fold(normalize_user_text(text))


@pytest.mark.parametrize('text', ['fpt xuống thấp nhất năm nào', 'ngày 25/11/2026 fpt lên cao nhất tới giá bao nhiêu vậy'])
def test_moved_wording_untouched_without_date_or_when_price_is_named(text):
    assert normalize_user_text(text).count('giá') <= 1 and 'có giá' not in normalize_user_text(text)


@pytest.mark.parametrize('text,expected', [
    ('total liabilities hợp nhất vcb 2024 bn', 'tong no phai tra hop nhat vcb'),
    ('total assets fpt 2024', 'tong tai san fpt'),
    ('net profit fpt 2024 bn', 'loi nhuan sau thue fpt'),
    ('equity vcb 2024', 'von chu so huu vcb'),
    ('consolidated net revenue fpt 2025', 'hop nhat doanh thu thuan fpt'),
])
def test_english_statement_items_in_company_question(text, expected):
    assert expected in _fold(normalize_user_text(text))


@pytest.mark.parametrize('text', ['private equity là gì', 'total liabilities là gì'])
def test_english_statement_items_need_a_company(text):
    assert normalize_user_text(text) == text
