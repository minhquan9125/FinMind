"""Canonicalize an unambiguous role lookup; never infer its holder or report year."""
import re
from .retrieval_flow.intent import _fold


def canonical_role_question(text,symbols,aliases):
    norm=_fold(text).strip(' .?!')
    if (re.search(r'https?://|\b(?:pho|cuu|nguyen|truoc|sau|mien nhiem|bo nhiem|bao nhieu tuoi|bctc)\b',norm)
            or re.search(r'\d[/-]\d',norm)):
        return None
    roles=[]
    for pattern,label,code in [
        (r'\bchu tich\b','Chủ tịch hội đồng quản trị',None),
        (r'\b(?:tong giam doc|(?<!ma )ceo)\b','Tổng giám đốc','CEO'),
        (r'\b(?:giam doc tai chinh|cfo)\b','Giám đốc tài chính','CFO')]:
        if re.search(pattern,norm):roles.append((label,code))
    if len(roles)!=1 or not re.search(r'\b(?:ai|nguoi nao|ten)\b',norm):return None
    label,role_code=roles[0];owners=set();matched_names=[]
    names={s.lower():(s,) for s in symbols};names.update(aliases)
    for name,targets in names.items():
        if len(targets)!=1:continue
        for match in re.finditer(r'\b'+re.escape(name)+r'\b',norm):
            if name.upper()==role_code and not re.search(r'\b(?:ma|co phieu|cp)\s*$',norm[:match.start()]):
                continue
            owners.add(targets[0]);matched_names.append(name)
    if len(owners)!=1:return None
    years=set(re.findall(r'\b(?:19|20|21)\d{2}\b',norm))
    if len(years)>1:return None
    remaining=norm
    for name in sorted(set(matched_names),key=len,reverse=True):
        remaining=re.sub(r'\b'+re.escape(name)+r'\b',' ',remaining)
    remaining=re.sub(r'\b(?:19|20|21)\d{2}\b',' ',remaining)
    allowed=set('ai la ten nguoi nao chu tich hoi dong quan tri hdqt tong giam doc tai chinh ceo cfo ct '
                'cua theo trong bao cao bc bctn nam cong ty doanh nghiep ngan hang ma co phieu '
                'ngoi ghe giu chuc vu duoc ghi nhan cho toi minh em biet giup ban bn oi z vay nhi a nhe'.split())
    allowed|=set('thi the v ad'.split())   # conversational fillers around a role question
    if not set(re.findall(r'\w+',remaining))<=allowed:return None
    suffix=(' theo báo cáo năm '+next(iter(years)) if years else
            ' theo báo cáo thường niên mới nhất' if re.search(r'\b(?:bao cao|bc|bctn)\b',norm) else '')
    return f'Ai là {label} {next(iter(owners))}{suffix}?'
