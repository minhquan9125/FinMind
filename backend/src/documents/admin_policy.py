"""Source-quality policy shared by manual and scheduled ingestion."""
from datetime import datetime, timedelta, timezone
import re
import unicodedata
from urllib.parse import urlparse


def source_attachments(payload):
    raw = payload.get('raw') or {}
    files = raw.get('files') or [] if isinstance(raw, dict) else []
    result = []
    for item in files:
        if not isinstance(item, dict): continue
        url = item.get('fileContentUrl') or ''
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.hostname in {'fireant.vn','mobiv2.fireant.vn'}:
            result.append({'name':item.get('fileName') or 'Tệp đính kèm','url':url})
    return result


def auto_review_reasons(payload):
    """Source-quality checks only; never asserts that financial claims are true."""
    reasons = []
    if (payload.get('extraction') or {}).get('requires_review'):
        reasons.append('OCR_REVIEW_REQUIRED')
    url = urlparse(payload.get('url') or '')
    raw = payload.get('raw') or {}
    if (payload.get('source') != 'fireant' or url.scheme != 'https' or url.hostname != 'fireant.vn'
            or not isinstance(raw, dict) or raw.get('type') != 1
            or not re.fullmatch(r'/bai-viet/[^/]+/\d+', url.path)
            or not raw.get('postID') or url.path.split('/')[-1] != str(raw.get('postID'))):
        reasons.append('UNCONFIRMED_PROVIDER_SOURCE')
    if len((payload.get('title') or '').strip()) < 6: reasons.append('SHORT_TITLE')
    body = (payload.get('content') or '').strip()
    folded = ''.join(c for c in unicodedata.normalize('NFD',body.lower().replace('đ','d')) if unicodedata.category(c) != 'Mn')
    attachments = source_attachments(payload)
    raw_html = str(raw.get('content') or raw.get('originalContent') or '') if isinstance(raw, dict) else ''
    # Full article text with an illustrative photo does not require OCR.
    image_text_required = (len(body) < 300 or len(body.split()) < 50
        or raw.get('isInfographic') is True
        or re.search(r'(?:chi tiet|noi dung|so lieu|tai lieu|thong tin).{0,50}(?:trong|tai)\s+(?:hinh|anh)', folded)) if isinstance(raw, dict) else False
    if '<img' in raw_html.lower() and not payload.get('extraction') and image_text_required:
        reasons.append('OCR_REQUIRED')
    elif attachments and (len(body) < 80 or (len(body) < 300 and re.search(r'nhu sau\s*[:.]?$|(?:xem|chi tiet).*(?:dinh kem|file|tai lieu)', folded))):
        reasons.append('ATTACHMENT_TEXT_REQUIRED')
    elif len(body) < 80 or len(body.split()) < 10:
        reasons.append('SHORT_OR_EMPTY_BODY')
    try:
        published = datetime.fromisoformat(payload['published_at'].replace('Z', '+00:00'))
        if not published.tzinfo or published > datetime.now(timezone.utc) + timedelta(days=1):
            reasons.append('UNCONFIRMED_PUBLICATION_DATE')
    except (KeyError, ValueError, TypeError, AttributeError): reasons.append('UNCONFIRMED_PUBLICATION_DATE')
    return reasons


def requires_source_extraction(payload):
    return not {'OCR_REQUIRED', 'ATTACHMENT_TEXT_REQUIRED'}.isdisjoint(auto_review_reasons(payload))
