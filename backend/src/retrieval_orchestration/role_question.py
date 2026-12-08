"""Canonicalize an unambiguous role lookup; never infer its holder or report year."""
import re
from .retrieval_flow.intent import _fold


_DIRECTOR_SUBROLE_SUFFIX = (
    r'(?:khoi|tai chinh|cong nghe|ky thuat|van hanh|nhan su|thong tin|tiep thi|'
    r'marketing|quan tri|rui ro|du lieu|tri tue|chien luoc|ngan hang|dau tu|'
    r'ban le|chi nhanh|ban|trung tam|kinh doanh|phap che|kiem toan|san xuat|'
    r'thuong mai|du an)\b'
)


def canonical_role_question(text,symbols,aliases):
    norm=_fold(text).strip(' .?!')
    if (re.search(r'https?://|\b(?:pho|cuu|nguyen|truoc|sau|mien nhiem|bo nhiem|bao nhieu tuoi|bctc)\b',norm)
            or re.search(r'\d[/-]\d',norm)):
        return None
    if re.search(r'\bchu tich\s+uy ban kiem toan\b', norm):
        return None
    roles=[]
    role_spans=[]
    for pattern,label,code in [
        (r'\b(?:truong|chu tich)\s+ban kiem soat\b','Trưởng Ban kiểm soát','SUPERVISORY_CHAIR'),
        (r'(?<!\btruong )\bchu tich(?!\s+ban kiem soat)\b','Chủ tịch hội đồng quản trị',None),
        (r'\b(?:tong giam doc|giam doc dieu hanh|(?<!ma )ceo)\b','Tổng giám đốc','CEO'),
        (r'(?<!\btong )\bgiam doc(?!\s+(?:dieu hanh\b|' + _DIRECTOR_SUBROLE_SUFFIX + r'))\b','Tổng giám đốc','CEO'),
        (r'\b(?:giam doc(?:\s+khoi)?\s+tai chinh|(?<!ma )cfo)\b','Giám đốc tài chính','CFO'),
        (r'\b(?:giam doc(?:\s+khoi)?\s+cong nghe|(?<!ma )cto)\b','Giám đốc công nghệ','CTO'),
        (r'\b(?:ke toan truong|(?<!ma )ktt)\b','Kế toán trưởng','CHIEF_ACCOUNTANT'),
        (r'\bthu ky cong ty\b','Thư ký công ty','COMPANY_SECRETARY')]:
        for role_match in re.finditer(pattern,norm):
            role_spans.append(role_match.span())
            if (label,code) not in roles:
                roles.append((label,code))
    if len(roles)!=1 or not re.search(r'\b(?:ai|nguoi nao|ten)\b',norm):return None
    label,role_code=roles[0];owners=set();matched_spans=[]
    names={s.lower():(s,) for s in symbols};names.update(aliases)
    for name,targets in names.items():
        if len(targets)!=1:continue
        for match in re.finditer(r'\b'+re.escape(name)+r'\b',norm):
            if any(start<=match.start() and match.end()<=end for start,end in role_spans):
                continue
            if name.upper()==role_code and not re.search(r'\b(?:ma|co phieu|cp)\s*$',norm[:match.start()]):
                continue
            owners.add(targets[0]);matched_spans.append(match.span())
    if len(owners)!=1:return None
    years=set(re.findall(r'\b(?:19|20|21)\d{2}\b',norm))
    if len(years)>1:return None
    chars=list(norm)
    for start,end in matched_spans:
        chars[start:end]=[' ']*(end-start)
    remaining=''.join(chars)
    remaining=re.sub(r'\b(?:19|20|21)\d{2}\b',' ',remaining)
    allowed=set('ai la ten nguoi nao chu tich hoi dong quan tri hdqt tong giam doc dieu hanh tai chinh cong nghe ceo cfo cto ct '
                'ke toan truong ban kiem soat bks ktt thu ky '
                'cua theo trong bao cao bc bctn nam cong ty doanh nghiep ngan hang tap doan ma co phieu '
                'ngoi ghe giu chuc vu duoc ghi nhan hien tai nay dang lam cho toi minh em biet giup ban bn oi z vay nhi a nhe'.split())
    allowed|=set('thi the v ad'.split())   # conversational fillers around a role question
    if not set(re.findall(r'\w+',remaining))<=allowed:return None
    suffix=(' theo báo cáo năm '+next(iter(years)) if years else
            ' theo báo cáo thường niên mới nhất' if re.search(r'\b(?:bao cao|bc|bctn)\b',norm) else '')
    return f'Ai là {label} {next(iter(owners))}{suffix}?'
