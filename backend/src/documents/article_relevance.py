"""Rank article identity by title and body before using publication time."""
import re
import math
from ..retrieval_orchestration.retrieval_flow.intent import _fold

STOP=set('cho toi minh mik em ban bn ad oi giup xin thay vua doc xem ke ro hon noi dung '
         'chi tiet tom tat bai viet bao tin tuc cua va la co cac nhung duoc trong voi tu '
         'tai o the nay do ai lam gi nao nhu sao dang ngay theo vay di nhe nha tim muon biet'.split())

def words(text):
    text=_fold(text).replace('evtol','xe bay').replace('phuong tien bay','xe bay')
    return set(re.findall(r'[a-z0-9]+',text))-STOP

def relevant_articles(question,refs):
    issuers={s.lower() for ref in refs for s in ref.get('symbols',[])}
    query=words(question)-issuers
    if len(query)<2:return []
    texts=[words(str(ref.get('title') or '')+' '+str(ref.get('content') or '')) for ref in refs]
    weights={word:1+math.log((len(refs)+1)/(1+sum(word in text for text in texts))) for word in query}
    scored=[]
    for ref,source in zip(refs,texts):
        overlap=len(query&source)
        score=overlap/len(query)
        if overlap>=2 and score>=.7:
            title=words(str(ref.get('title') or ''))
            relevance=sum(weights[word]*(int(word in source)+int(word in title)) for word in query)
            scored.append((relevance,ref))
    if not scored:return []
    best=max(score for score,_ in scored)
    return [ref for score,ref in scored if score==best]
