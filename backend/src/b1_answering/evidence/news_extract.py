"""Exact source excerpts for indexed admin News when generation is unavailable."""
import re

from .grounded import _fold, validate_grounded
from .citations import CitationError


def missing_quarters(question, evidence):
    pattern = r'\b(?:quy\s*|q)([1-4])\b'
    requested = set(re.findall(pattern, _fold(question)))
    present = set(re.findall(pattern, _fold('\n'.join(e['passage'] for e in evidence.values()))))
    return sorted(requested - present)


def missing_years(question, evidence):
    # Calendar dates identify publication/events, not annual reporting periods.
    query=_fold(question)
    query=re.sub(r'\b\d{1,2}[/.-]\d{1,2}[/.-]20\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b',' ',query)
    requested=set(re.findall(r'\b20\d{2}\b',query))
    text=_fold('\n'.join(e['passage'] for e in evidence.values()))
    # Law numbers such as 96/2020/TT-BTC are not a reporting-period assertion.
    present=set(re.findall(r'(?:\bnam\s*|\b(?:q[1-4]|quy\s*[1-4])\s*[/\-]?\s*(?:nam\s*)?)(20\d{2})',text))
    return sorted(requested-present)


def source_excerpt(question, evidence, scope):
    """Return exact, validated passages only; never infer facts or repair OCR."""
    query = _fold(question)
    if (scope.get('_admin_source_url') and re.search(
            r'\b(?:tom tat|noi dung|noi gi|noi ve gi|ke ro hon)\b', query)):
        claims=[]
        ordered=sorted(evidence.items(),key=lambda pair:
            ((pair[1].get('locator') or {}).get('reconstruction') or {}).get('chunk_index',0))
        for eid,item in ordered:
            if (item.get('source_type')!='NEWS' or item.get('source_verified') is not True
                    or (item.get('locator') or {}).get('url')!=scope['_admin_source_url']):continue
            for line in item['passage'].splitlines()[1:]:
                if len(line.strip())<40:continue
                quote=line.strip()
                if len(quote)>300:quote=quote[:300].rsplit(' ',1)[0]
                claim={'text':quote,'evidence_ids':[eid],
                       'support_quotes':[{'evidence_id':eid,'quote':quote}]}
                try:validate_grounded({'claims':[claim]},evidence,scope)
                except CitationError:continue
                if not any(c['text']==quote for c in claims):claims.append(claim)
                break
            if len(claims)==2:break
        if claims:return validate_grounded({'claims':claims},evidence,scope)
        return None
    reason = any(term in query for term in ('nguyen nhan', 'vi sao', 'tai sao'))
    all_metrics = ('doanh thu','loi nhuan gop','loi nhuan sau thue',
                   'chi phi tai chinh','loi nhuan khac')
    metrics = [term for term in all_metrics if term in query]
    if reason:
        terms = ('chu yeu', 'lien quan', 'nguyen nhan')
    elif 'loi nhuan sau thue' in query or 'lnst' in query:
        terms = ('loi nhuan sau thue',)
    else:
        return None
    candidates = []
    for eid, item in evidence.items():
        if item.get('source_type') != 'NEWS': continue
        passage = item['passage']
        lines = list(re.finditer(r'[^\n]+', passage))
        for i, line in enumerate(lines[1:], 1):
            text = line.group()
            folded = _fold(text)
            if not any(term in folded for term in terms): continue
            score = 0
            if reason:
                if any(term in folded for term in all_metrics) and not any(term in folded for term in metrics):
                    continue
                window = folded + (' ' + _fold(lines[i+1].group()) if i+1 < len(lines) else '')
                score = 20 * sum(term in folded for term in metrics) + 10 * sum(term in window for term in metrics)
                if not metrics: continue
            else:
                score = 10 * bool(re.search(r'\d[\d.,]{5,}', text))
            if not score: continue
            start = lines[i-1].start() if not reason and re.search(r'\b(?:q[1-4]|dien giai)\b', _fold(lines[i-1].group())) else line.start()
            end = line.end()
            next_is_other_metric = reason and i+1 < len(lines) and any(
                term in _fold(lines[i+1].group()) for term in all_metrics if term not in metrics)
            if reason and i+1 < len(lines) and not next_is_other_metric and lines[i+1].end()-start <= 300:
                end = lines[i+1].end()
            quote = passage[start:end]
            if len(quote) > 300:
                quote = quote[:300].rsplit(' ', 1)[0]
            candidates.append((score, eid, quote))
    for _, eid, quote in sorted(candidates, key=lambda c:c[0], reverse=True):
        try:
            return validate_grounded({'claims':[{'text':quote,'evidence_ids':[eid],
                'support_quotes':[{'evidence_id':eid,'quote':quote}]}]}, evidence, scope)
        except CitationError:
            continue
    return None
