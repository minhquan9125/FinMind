"""Useful operator diagnostics without persisting credentials or raw responses."""
import logging
import re
import traceback
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)


def redact(value, limit=800, *, multiline=False):
    text = str(value)
    text = re.sub(r'\bPRIVATE_[A-Z0-9_]+\b', '[redacted]', text)
    text = re.sub(r'(?i)\b(?:postgres(?:ql)?|redis|mongodb(?:\+srv)?)://[^\s\'"<>]+',
                  '[connection redacted]', text)
    def safe_url(match):
        try:
            url = urlsplit(match[0])
            return urlunsplit((url.scheme, url.hostname or '', url.path, '', ''))
        except ValueError:
            return '[URL redacted]'
    text = re.sub(r'https?://[^\s\'"<>]+', safe_url, text)
    text = re.sub(r'(?i)\bBearer\s+[^\s\'",;]+', 'Bearer [redacted]', text)
    text = re.sub(r'''(?ix)(["']?(?:password|passwd|token|secret|api[_-]?key|authorization|\w*database_url)["']?\s*[:=]\s*)(?:["'][^"']*["']|[^\s,;]+)''',
                  r'\1[redacted]', text)
    return (text if multiline else ' '.join(text.split()))[:limit]


def describe_error(exc, phase, *, provider=None):
    message = redact(exc) or 'The operation failed without an exception message.'
    code = message if re.fullmatch(r'[A-Z][A-Z0-9_]{2,100}', message) else type(exc).__name__
    result = dict(code=code, error_type=type(exc).__name__, message=message, phase=phase,
                  occurred_at=datetime.now(timezone.utc).isoformat())
    if provider:
        result['provider'] = provider
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None)
    if isinstance(status, int):
        result['http_status'] = status
    return result


def failure_fields(exc, phase, *, job_id=None, provider=None):
    detail = describe_error(exc, phase, provider=provider)
    trace = redact(''.join(traceback.format_exception(exc)), 12000, multiline=True)
    logger.error('Job failure job=%s phase=%s code=%s\n%s', job_id, phase, detail['code'], trace)
    # Preserve the legacy field consumed by existing clients and tests.
    return {'error': detail['code'], 'error_detail': detail}
