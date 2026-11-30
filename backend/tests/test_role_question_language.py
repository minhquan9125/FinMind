import pytest
from src.retrieval_orchestration.role_question import canonical_role_question
SYMBOLS={'FPT','VCB','CEO','DTT'}
ALIASES={'fpt':('FPT',),'vcb':('VCB',),'vietcombank':('VCB',)}


@pytest.mark.parametrize('text',[
 'ai la chu tich hoi dong quan tri fpt theo bao cao nam 2025',
 'fpt bc năm 2025 chủ tịch hội đồng quản trị là ai z',
 'trong báo cáo năm 2025 ai ngồi ghế chủ tịch fpt vậy bạn',
])
def test_equivalent_role_queries_share_issuer_role_and_year(text):
    assert canonical_role_question(text,SYMBOLS,ALIASES)=='Ai là Chủ tịch hội đồng quản trị FPT theo báo cáo năm 2025?'


def test_other_role_and_company_are_preserved():
    assert canonical_role_question('CEO Vietcombank năm 2024 là ai?',SYMBOLS,ALIASES)=='Ai là Tổng giám đốc VCB theo báo cáo năm 2024?'
    assert canonical_role_question('Chủ tịch mã CEO năm 2025 là ai?',SYMBOLS,ALIASES)=='Ai là Chủ tịch hội đồng quản trị CEO theo báo cáo năm 2025?'


@pytest.mark.parametrize('text',[
 'Ai là phó chủ tịch FPT năm 2025?', 'Ai là cựu chủ tịch FPT?',
 'Ai là Chủ tịch FPT trước năm 2025?', 'Ai là Chủ tịch FPT và VCB?',
 'Ai là Chủ tịch FPT ngày 01/01/2025?', 'Theo bài báo ai là Chủ tịch FPT?',
 'Ông Nam có phải là Chủ tịch FPT?', 'Ai là Chủ tịch FPT theo BCTC năm 2025?',
 'Ai là Chủ tịch FPT năm 2024 và 2025?', 'Ai là Chủ tịch ABC năm 2025?',
])
def test_qualifications_and_ambiguity_keep_existing_resolution(text):
    assert canonical_role_question(text,SYMBOLS,ALIASES) is None
