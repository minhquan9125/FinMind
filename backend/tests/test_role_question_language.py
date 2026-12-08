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


@pytest.mark.parametrize('text,expected', [
    ('theo bạn ai là giám đốc fpt', 'Ai là Tổng giám đốc FPT?'),
    ('giám đốc điều hành vietcombank hiện nay là ai vậy', 'Ai là Tổng giám đốc VCB?'),
    ('ai là kế toán trưởng fpt', 'Ai là Kế toán trưởng FPT?'),
    ('ai là trưởng ban kiểm soát vcb năm 2024', 'Ai là Trưởng Ban kiểm soát VCB theo báo cáo năm 2024?'),
    ('ai là giám đốc công nghệ fpt', 'Ai là Giám đốc công nghệ FPT?'),
    ('ai là thư ký công ty fpt', 'Ai là Thư ký công ty FPT?'),
])
def test_colloquial_director_and_officer_queries_canonicalize_to_exact_role(text, expected):
    assert canonical_role_question(text, SYMBOLS, ALIASES) == expected


@pytest.mark.parametrize('question,expected_code', [
    ('theo bạn ai là giám đốc fpt', 'CEO'),
    ('Theo bài báo ai là giám đốc FPT?', 'CEO'),
    ('ai là phó giám đốc fpt', 'DEPUTY_CEO'),
    ('PTGĐ FPT là ai?', 'DEPUTY_CEO'),
    ('ai là kế toán trưởng fpt', 'CHIEF_ACCOUNTANT'),
    ('KTT của VCB là ai?', 'CHIEF_ACCOUNTANT'),
    ('ai là trưởng ban kiểm soát fpt', 'SUPERVISORY_CHAIR'),
    ('ai là phó trưởng ban kiểm soát vcb', 'DEPUTY_SUPERVISORY_CHAIR'),
    ('ai là giám đốc công nghệ fpt', 'CTO'),
    ('ai là giám đốc nhân sự vcb', 'CHRO'),
    ('ai là giám đốc vận hành fpt', 'COO'),
    ('ai là thư ký công ty fpt', 'COMPANY_SECRETARY'),
    ('ai là người phụ trách quản trị công ty fpt', 'GOVERNANCE_OFFICER'),
    ('ai là thành viên hđqt độc lập fpt', 'INDEPENDENT_BOARD_MEMBER'),
    ('ban kiểm soát fpt gồm những ai', 'SUPERVISORY_BOARD'),
])
def test_scope_resolver_assigns_specific_position_codes_instead_of_unfiltered_graph(question, expected_code):
    from src.retrieval_orchestration.hybrid_router.decision_engine import ScopeResolver

    resolved = ScopeResolver().resolve(question)
    assert resolved.route_hint == 'GRAPH'
    assert resolved.scope.position_code == expected_code
    assert resolved.scope.relation_types == ['HOLDS_ROLE']


def test_position_matches_isolates_specific_roles_and_dual_titles():
    from src.retrieval_orchestration.hybrid_router.decision_engine import position_matches

    assert position_matches('Tổng Giám đốc', 'CEO')
    assert position_matches('Giám đốc', 'CEO')
    assert position_matches('THÀNH VIÊN HỘI ĐỒNG QUẢN TRỊ, TỔNG GIÁM ĐỐC', 'CEO')
    assert position_matches('THÀNH VIÊN HỘI ĐỒNG QUẢN TRỊ, TỔNG GIÁM ĐỐC', 'BOARD')

    assert not position_matches('Chủ tịch Hội đồng quản trị', 'CEO')
    assert not position_matches('Ủy viên Hội đồng quản trị', 'CEO')
    assert not position_matches('Ủy viên Hội đồng quản trị độc lập', 'CEO')
    assert not position_matches('Phó Tổng Giám đốc', 'CEO')
    assert not position_matches('Giám đốc Khối Công nghệ', 'CEO')
    assert not position_matches('Giám đốc Tài chính', 'CEO')
    assert not position_matches('Giám đốc VietinBank TP. Hà Nội', 'CEO')

    assert position_matches('Ủy viên Hội đồng quản trị độc lập', 'INDEPENDENT_BOARD_MEMBER')
    assert position_matches('Ủy viên Hội đồng quản trị độc lập', 'BOARD')
    assert not position_matches('Ủy viên Hội đồng quản trị', 'INDEPENDENT_BOARD_MEMBER')
    assert position_matches('Ủy viên Hội đồng quản trị', 'BOARD')


def test_specific_person_role_lookup_extracts_person_name():
    from src.retrieval_orchestration.hybrid_router.decision_engine import ScopeResolver

    r = ScopeResolver().resolve('Ông Bùi Quang Ngọc giữ chức vụ gì tại FPT?')
    assert r.route_hint == 'GRAPH'
    assert r.scope.person_name == 'bui quang ngoc'
    assert r.scope.companies == ['FPT']
    assert r.scope.relation_types == ['HOLDS_ROLE']


def test_giam_doc_never_matches_doc_ticker_while_explicit_doc_remains_valid():
    from src.retrieval_orchestration.live_research import analyze_live

    symbols_with_doc = SYMBOLS | {'DOC'}
    for ambiguous in (
        'Ai là giám đốc công ty này?',
        'Ai la giam doc cong ty nay?',
        'Tổng giám đốc công ty này là ai?',
    ):
        assert canonical_role_question(ambiguous, symbols_with_doc, ALIASES) is None
        decision = analyze_live(ambiguous)
        assert decision['scope'].get('companies') in (None, [])
        assert decision['decision'] == 'ASK_CLARIFICATION'
        assert decision['reason_code'] == 'MISSING_COMPANY'

    assert canonical_role_question('Ai là giám đốc FPT?', symbols_with_doc, ALIASES) == 'Ai là Tổng giám đốc FPT?'
    assert canonical_role_question('Ai là giám đốc DOC?', symbols_with_doc, ALIASES) == 'Ai là Tổng giám đốc DOC?'
    assert canonical_role_question('Ai là Tổng giám đốc mã DOC?', symbols_with_doc, ALIASES) == 'Ai là Tổng giám đốc DOC?'
    assert analyze_live('Tổng giám đốc VCB là ai?')['scope']['companies'] == ['VCB']
    assert analyze_live('Ai là giám đốc DOC?')['scope']['companies'] == ['DOC']
