"""Bounded user-language repair. Never rewrite evidence, identifiers or numbers.

Financial abbreviations are expanded only with an independent issuer/context;
explicit ticker requests retain priority. Unknown names are never spell-corrected.
"""
import re
import unicodedata
from .retrieval_flow.intent import _fold


def _replace(text, pattern, replacement, *, protect_ticker=False, ascii_only=False):
    parts, offsets = [], []
    for index, char in enumerate(text):
        part = char if char.isspace() else _fold(char)
        parts.append(part);offsets.extend([index]*len(part))
    folded = ''.join(parts)
    protected = [(m.start(), m.end()) for m in re.finditer(r'https?://\S+|\b\S+@\S+\b', text)]
    for match in reversed(list(re.finditer(pattern, folded, re.I))):
        start, end = offsets[match.start()], offsets[match.end()-1]+1
        if any(start < stop and end > begin for begin, stop in protected):
            continue
        if ascii_only and not text[start:end].isascii():continue
        if protect_ticker and re.search(r'\b(?:ma|co phieu|ticker|cp)\s*$',_fold(text[:start])):
            continue
        text = text[:start] + replacement + text[end:]
    return text


DOMAIN_PHRASES = {
    'tong tai san': 'tổng tài sản', 'tai san': 'tài sản',
    'doanh thu thuan': 'doanh thu thuần', 'doanh thu': 'doanh thu',
    'tong no phai tra': 'tổng nợ phải trả', 'no phai tra': 'nợ phải trả',
    'loi nhuan sau thue': 'lợi nhuận sau thuế', 'loi nhuan truoc thue': 'lợi nhuận trước thuế',
    'hop nhat': 'hợp nhất', 'rieng le': 'riêng lẻ',
    'chu tich hoi dong quan tri': 'Chủ tịch hội đồng quản trị',
    'hoi dong quan tri': 'hội đồng quản trị', 'chu tich': 'Chủ tịch',
    'cong ty con': 'công ty con', 'cong ty lien ket': 'công ty liên kết',
    'bao cao thuong nien': 'báo cáo thường niên', 'bao cao tai chinh': 'báo cáo tài chính',
    'gia dong cua': 'giá đóng cửa', 'dong cua': 'đóng cửa', 'mo cua': 'mở cửa',
    'khoi luong giao dich': 'khối lượng giao dịch', 'khoi luong': 'khối lượng',
    'trung binh': 'trung bình', 'gan nhat': 'gần nhất', 'moi nhat': 'mới nhất',
    'tin tuc': 'tin tức', 'bai viet': 'bài viết', 'tom tat': 'tóm tắt',
    'doi tac': 'đối tác', 'nhat ban': 'Nhật Bản', 'quang ninh': 'Quảng Ninh',
    'phuong tien bay': 'phương tiện bay', 'xe bay': 'xe bay',
}


# Multi-word domain terms whose one-character typos are repaired. Extra entries cover price
# superlatives; DOMAIN_PHRASES itself is unchanged.
_TYPO_PHRASES = {**{k: v for k, v in DOMAIN_PHRASES.items()
                    if ' ' in k and len(k) >= 7 and k not in ('nhat ban', 'quang ninh', 'xe bay', 'doi tac', 'bai viet', 'tin tuc', 'tom tat')},
                 'cao nhat': 'cao nhất', 'thap nhat': 'thấp nhất'}


def _one_edit(a, b):
    """True when a and b differ by exactly one insertion, deletion or substitution."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i+1:] if len(a) < len(b) else a[i+1:] == b[i+1:]


def repair_domain_typos(text, symbols=()):
    """Repair a one-character typo inside a known multi-word financial term.

    Only one word of the term may differ. For a two-word term that word must not itself be a
    valid syllable ("tại sao" never becomes "tài sản"); three-word terms carry enough context.
    Tickers, numbers and URLs are never touched.
    """
    from .input_normalization import _rules
    vocabulary = _rules()[1]
    tickers = {s.lower() for s in symbols}
    words = re.findall(r'\w+', _fold(re.sub(r'https?://\S+', ' ', text)))
    for phrase, accented in sorted(_TYPO_PHRASES.items(), key=lambda kv: -len(kv[0])):
        target = phrase.split()
        size = len(target)
        for start in range(len(words) - size + 1):
            window = words[start:start+size]
            diffs = [i for i in range(size) if window[i] != target[i]]
            if len(diffs) != 1:
                continue
            typo, wanted = window[diffs[0]], target[diffs[0]]
            if (any(ch.isdigit() for ch in typo) or typo in tickers or len(typo) < 2
                    or not _one_edit(typo, wanted) or (size == 2 and typo in vocabulary)
                    or (window == ['cong', 'ty', 'co'] and start + 3 < len(words) and words[start + 3] == 'phan')):
                continue
            text = _replace(text, r'\b' + r'\s+'.join(map(re.escape, window)) + r'\b', accented)
            words[start:start+size] = target
    return text


def normalize_conversational(text, context=None, symbols=()):
    text = re.sub(r'\s+',' ',unicodedata.normalize('NFC', text)).strip()
    norm = _fold(text).strip(' .?!')
    source_words=set(re.findall(r'\w+',norm))
    if (('nguon' in source_words or {'trich','dan'}<=source_words)
            and source_words<=set('cho giup toi minh mik em ban bn b ad oi xin xem nguon trich dan dau o nao di voi nhe nha cua cau tra loi truoc vua roi so lieu nay'.split())):
        return 'Xem nguồn'
    # Source commands have a different meaning for trailing "bn" (bạn).
    if re.fullmatch(r'(?:(?:cho|giup) (?:toi|minh|mik|em) )?(?:xem |cho xem )?'
                    r'(?:nguon|trich dan)(?: dau| o dau| nao| cua cau truoc)?'
                    r'(?: (?:di|voi|nhe|nha|ban|bn|ad|oi))*', norm):
        return 'Xem nguồn'
    if re.fullmatch(r'(?:xin chao|chao|hi|hello|helo)(?: (?:ban|bn|b|ad|anh|chi|em|team|a|oi|nhe|nha))*', norm):
        return 'Xin chào'
    if re.fullmatch(r'(?:chi tiet hon|chi tiet them|noi ro hon|cu the hon)'
                    r'(?: (?:di|voi|nhe|ban|bn|ad|oi|giup|minh|mik))*', norm):
        return 'Chi tiết hơn'
    text = repair_domain_typos(text, symbols)
    mentioned ={m[0].upper() for m in re.finditer(r'\b[A-Za-z]{3,5}\b', text)
                 if m[0].upper() in symbols}
    independent = mentioned - {'TTS','DTT','NPT','VCSH','LNST','LNTT','VĐL'}
    if not independent and re.search(r'\b(?:tts|dtt|npt|vcsh|lnst|lntt)\b',norm):
        from .hybrid_router.decision_engine import DEFAULT_COMPANIES
        independent={ids[0] for alias,ids in DEFAULT_COMPANIES.items()
                     if len(alias)>3 and re.search(r'\b'+re.escape(alias)+r'\b',norm)}
    financial = bool(independent or (context or {}).get('source_type') == 'BCTC')
    if financial:
        abbreviations = {'tts':'tổng tài sản','dtt':'doanh thu thuần','npt':'nợ phải trả',
                         'vcsh':'vốn chủ sở hữu','lnst':'lợi nhuận sau thuế','lntt':'lợi nhuận trước thuế'}
        for alias, phrase in abbreviations.items():
            # "mã DTT" is a ticker even when another issuer is mentioned.
            text = _replace(text, r'\b'+alias+r'\b', phrase, protect_ticker=True)
        text = _replace(text, r'\btong ts\b', 'tổng tài sản')
        text = _replace(text, r'\bdt thuan\b', 'doanh thu thuần')
        # English statement line items, only inside a company financial question.
        for pattern, phrase in [
            (r'\b(?:total )?liabilities\b','tổng nợ phải trả'), (r'\btotal assets\b','tổng tài sản'),
            (r'\bnet (?:revenue|sales)\b','doanh thu thuần'),
            (r'\b(?:net profit|net income|profit after tax|npat)\b','lợi nhuận sau thuế'),
            (r'\b(?:profit before tax|pbt)\b','lợi nhuận trước thuế'),
            (r"\b(?:total |owners'? |shareholders'? )?equity\b",'vốn chủ sở hữu'),
            (r'\bconsolidated\b','hợp nhất')]:
            text = _replace(text, pattern, phrase)
        if re.search(r'\b(?:tai san|doanh thu|loi nhuan|no phai tra|von chu so huu)\b', _fold(text)):
            text = _replace(text, r'(?<!tai )(?<!o )(?<!tp )\bhn\b', 'hợp nhất')
    if symbols:
        sym_set = {s.upper() for s in symbols}
        # Drop Vietnamese colloquial classifier "con" right before a ticker ("con FPT"),
        # never touching conjunction "còn" or "công ty con <TICKER>".
        def _drop_colloquial_con(match):
            ticker = match.group(1)
            prefix_folded = _fold(text[:match.start()])
            if ticker.upper() in sym_set and not re.search(r'\b(?:cong ty|cty|co)\s*$', prefix_folded):
                return ticker
            return match.group(0)
        text = re.sub(r'\b[Cc][Oo][Nn]\s+([A-Za-z]{3,5})\b', _drop_colloquial_con, text)
    for pattern, phrase in [
        (r'\bct hdqt\b','Chủ tịch hội đồng quản trị'),
        (r'\bchu tic\b','Chủ tịch'), (r'\bchu tich hdqt\b','Chủ tịch hội đồng quản trị'),
        (r'\bngoi ghe chu tich\b','là Chủ tịch'),
        (r'\bcty con\b','công ty con'), (r'\bcac cty\b','các công ty'),
        (r'\bcong ty conn\b','công ty con'),
        (r'\bbank\b','ngân hàng'),
        (r'\b(?:lai rong|loi nhuan rong|lai sau thue)\b','lợi nhuận sau thuế'),
        (r'\blai truoc thue\b','lợi nhuận trước thuế'),
        (r'\bdoanh so\b','doanh thu'),
        (r'\btin (?:hot|nong)\b','tin tức mới nhất'),
        (r'\btrung bin\b','trung bình'), (r'\bdoan thu\b','doanh thu'),
        (r'\bkl gd\b','khối lượng giao dịch'), (r'\bklgd\b','khối lượng giao dịch'),
        (r'\bkhop (?:duoc )?bao nhieu (?:co phieu|cp)\b','khối lượng giao dịch bao nhiêu cổ phiếu'),
        (r'\b(?:dang|hien|hien dang) lam chu tich\b','là Chủ tịch'), (r'\bchairman\b','Chủ tịch'),
        (r'\bgia (?:dc|chot phien|chot)\b','giá đóng cửa'),
        (r'\bchot gia\b','giá đóng cửa'), (r'\bkhop bao nhieu co\b','khối lượng giao dịch bao nhiêu cổ phiếu'),
    ]:
        text = _replace(text, pattern, phrase)
    text = _replace(text,r'\bbai\b','bài',ascii_only=True)
    # "xuống thấp nhất" / "lên cao nhất" next to a trading date is the bar's low/high price.
    if (not re.search(r'\bgia\b', _fold(text))
            and re.search(r'\d{1,2}/\d{1,2}(?:/\d{4})?|\bphien\b', _fold(text))):
        text = _replace(text, r'\b(?:xuong|cham|rot)(?: muc)? thap nhat\b', 'có giá thấp nhất')
        text = _replace(text, r'\b(?:len|cham|vot)(?: muc)? cao nhat\b', 'có giá cao nhất')
    price = bool(re.search(r'\b(?:gia|close|open|volume|khoi luong)\b', _fold(text)))
    # English bar fields (high/low/open/vol) name a price only next to a trading date or session.
    if re.search(r'\b(?:high|low|open|vol)\b', _fold(text)) and re.search(r'\d{1,2}/\d{1,2}(?:/\d{4})?|\bphien\b', _fold(text)):
        for pattern, phrase in [(r'\bhigh\b','giá cao nhất'), (r'\blow\b','giá thấp nhất'),
                                (r'\bopen\b','giá mở cửa'), (r'\bvol\b','khối lượng giao dịch')]:
            text = _replace(text, pattern, phrase)
        price = True
    from .input_normalization import ENGLISH_TERMS
    if price and not set(_fold(text).split()) <= ENGLISH_TERMS:
        for pattern, phrase in [(r'\b(?:avg|average|tb)\b','trung bình'),
                                (r'\bclose\b','đóng cửa'), (r'\bvolume\b','khối lượng'),
                                (r'\bphien moi nhat\b','phiên gần nhất')]:
            text = _replace(text, pattern, phrase)
    from .role_question import canonical_role_question
    from .hybrid_router.decision_engine import DEFAULT_COMPANIES
    role = canonical_role_question(text, symbols, DEFAULT_COMPANIES)
    if role:
        return role
    # A complete company-business question, not a personnel or news question.
    profile = re.fullmatch(r'(?:(?:ban oi|cho (?:toi|minh|em) hoi|(?:toi|minh|em) muon biet|giai thich giup (?:toi|minh|em)) )?'
                          r'([a-z][a-z ]{1,79}?)\s+(?:lam gi|kinh doanh gi|hoat dong (?:trong )?linh vuc gi|chuyen ve gi)'
                          r'(?: (?:vay|the|z|ban|bn|oi|a|nhi|nhe))*[ .?!]*', _fold(text))
    if profile:
        issuer=profile[1].upper() if profile[1].upper() in symbols else None
        if issuer is None:
            from .hybrid_router.decision_engine import DEFAULT_COMPANIES
            named=DEFAULT_COMPANIES.get(profile[1])
            if named and len(named)==1:issuer=named[0]
        if issuer:return 'Thông tin công ty '+issuer
    # Other complete wordings of "what business is <company> in": the whole question must be
    # company + business-line phrase + question word, so financial/news questions never match.
    business = re.fullmatch(r'([a-z][a-z ]{1,79}?)\s+(?:'
        r'(?:hoat dong|kinh doanh|kd)(?: kinh doanh)?(?: chinh)?(?: trong)? (?:linh vuc|nganh|nganh nghe|mang)(?: kinh doanh| chinh)? (?:gi|nao)'
        r'|(?:la )?(?:cong ty|doanh nghiep|ngan hang|tap doan) (?:lam|hoat dong|kinh doanh) (?:ve |trong )?(?:linh vuc |mang |nganh )?(?:cai )?gi'
        r'|lam (?:ve )?(?:linh vuc |mang |nganh )?cai gi'
        r'|business(?: chinh)? la gi)'
        r'(?: (?:vay|the|z|v|ban|bn|oi|a|nhi|nhe|ad|ha))*[ .?!]*', _fold(text))
    if business:
        name=business[1]
        issuer=name.upper() if name.upper() in symbols else None
        if issuer is None:
            named=DEFAULT_COMPANIES.get(name)
            if named and len(named)==1:issuer=named[0]
        if issuer:return 'Thông tin công ty '+issuer
    for phrase in sorted(DOMAIN_PHRASES, key=len, reverse=True):
        text = _replace(text, r'\b'+re.escape(phrase)+r'\b', DOMAIN_PHRASES[phrase])
    return text
