"""Scope and result contracts; live checks use the primary PostgreSQL corpus."""
import copy
import pytest
from src.retrieval_orchestration.report_availability import explicit_annual_scope,availability_result,annual_year_followup

SCOPE={'companies':['FPT'],'periods':['2030'],'source_type':'BCTN'}
INVENTORY={'corpus_version_id':'59b3f8b0-4f2c-5d61-b66f-bbefc8d8ca0a',
           'index_version_id':'f379424e-5195-40ed-9fd1-102c2de43c16',
           'years_by_company':{'FPT':['2024','2025']}}

def test_explicit_annual_report_request_is_eligible():
    assert explicit_annual_scope({'decision':'SEARCH','scope':SCOPE})==SCOPE

@pytest.mark.parametrize('overrides',[
    {'source_type':'NEWS'},{'source_type':'BCTC'},{'periods':['LATEST_AVAILABLE_PERIOD']},
    {'periods':['2024','2030']},{'companies':['FPT','VCB']},{'companies':[]},
    {'periods':['2030-Q1']},
])
def test_other_topics_defaults_and_partial_comparisons_keep_existing_flow(overrides):
    assert explicit_annual_scope({'decision':'SEARCH','scope':{**SCOPE,**overrides}}) is None

def test_source_reference_does_not_need_report_precheck():
    assert explicit_annual_scope({'decision':'RESOLVE_REFERENCE','scope':SCOPE}) is None

def test_absence_requires_version_bound_metadata_and_keeps_requested_year():
    original=copy.deepcopy(SCOPE)
    result=availability_result(SCOPE,INVENTORY)
    assert result['status']=='NO_DATA' and result['reason_code']=='REPORT_YEAR_NOT_IN_CORPUS'
    assert result['scope']['periods']==['2030'] and result['evidence_pack'] is None
    assert '2025' in result['message'] and '2030' in result['message']
    assert SCOPE==original
    assert availability_result({**SCOPE,'periods':['2025']},INVENTORY) is None

@pytest.mark.parametrize('failure',['REPORT_AVAILABILITY_TIMEOUT','REPORT_AVAILABILITY_UNAVAILABLE'])
def test_metadata_failure_is_not_reported_as_missing_data(failure):
    result=availability_result(SCOPE,failure=failure)
    assert result['status']=='SYSTEM_UNAVAILABLE' and result['reason_code']==failure
    assert '_report_availability' not in result['scope']

@pytest.mark.parametrize('inventory',[
    {},{**INVENTORY,'years_by_company':{}},
    {**INVENTORY,'years_by_company':{'FPT':['not-a-year']}},
    {**INVENTORY,'corpus_version_id':'unbound'},
])
def test_invalid_catalogue_cannot_establish_absence(inventory):
    with pytest.raises((ValueError,KeyError,TypeError)):
        availability_result(SCOPE,inventory)


@pytest.mark.parametrize('question',['2025','năm 2025','vậy năm 2025 thì sao?',
                                    'thế còn 2025?', 'còn năm 2025 nhỉ?'])
def test_year_selection_reuses_the_report_subject(question):
    context={**SCOPE,'_annual_question':'Ai là Chủ tịch FPT theo BCTN năm 2030?'}
    assert annual_year_followup(question,context)=='Ai là Chủ tịch FPT theo BCTN năm 2025?'

@pytest.mark.parametrize('question',['VCB năm 2025 thì sao?','FPT có công ty con nào năm 2025?',
                                    '2024 và 2025','nguồn đâu?'])
def test_year_selection_does_not_intercept_explicit_new_subjects(question):
    context={**SCOPE,'_annual_question':'Ai là Chủ tịch FPT theo BCTN năm 2030?'}
    assert annual_year_followup(question,context) is None

@pytest.mark.parametrize('overrides',[
    {'source_type':'NEWS'}, {'source_type':'BCTC'}, {'companies':['FPT','VCB']},
    {'_annual_question':'Theo BCTN 2030, kế hoạch cho năm 2031 là gì?'},
    {'_annual_question':'Theo BCTN mới nhất, ai là chủ tịch?'},
    {'_annual_question':'Tóm tắt https://example.org/2030/report'},
])
def test_year_selection_requires_one_unambiguous_previous_report_year(overrides):
    context={**SCOPE,'_annual_question':'Ai là Chủ tịch FPT theo BCTN năm 2030?',**overrides}
    assert annual_year_followup('2025',context) is None
