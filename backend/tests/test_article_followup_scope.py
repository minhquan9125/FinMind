from src.retrieval_orchestration.article_followup import selected_article_scope

def item(url,verified=True):
    return {'source_type':'NEWS','source_verified':verified,'locator':{'url':url}}

def test_selected_article_can_supply_a_summary_excerpt_without_losing_scope():
    scope={'companies':['ABC'],'_article_urls':['https://example.org/a'],'_article_anchor':{'chunks':['one']}}
    bound=selected_article_scope(scope,{'items':[item('https://example.org/a')]})
    assert bound['_allow_source_extract'] and bound['_admin_source_url']=='https://example.org/a'
    assert bound['_article_anchor']==scope['_article_anchor']
    assert '_allow_source_extract' not in scope

def test_lists_mixed_sources_and_unverified_passages_cannot_enable_excerpts():
    scope={'_article_urls':['https://example.org/a']}
    for pack in [{'items':[]},{'items':[item('https://example.org/b')]},
                 {'items':[item('https://example.org/a',False)]},
                 {'items':[item('https://example.org/a'),item('https://example.org/b')]}]:
        assert '_allow_source_extract' not in selected_article_scope(scope,pack)
    assert '_allow_source_extract' not in selected_article_scope({}, {'items':[item('https://example.org/a')]})
