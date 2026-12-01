"""Enable source excerpts only for the single article explicitly selected in chat."""

def selected_article_scope(scope,pack):
    urls=scope.get('_article_urls') or []
    items=pack.get('items') or []
    if (len(urls)!=1 or not items
            or any(item.get('source_type')!='NEWS' or item.get('source_verified') is not True
                   or (item.get('locator') or {}).get('url')!=urls[0] for item in items)):
        return scope
    return {**scope,'_allow_source_extract':True,'_admin_source_url':urls[0]}
