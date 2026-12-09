"""Runtime-editable retrieval parameters (Vector Top-K & Graph relation limit) for Admin Configuration."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

DEFAULTS = {
    'vector_top_k': 5,
    'graph_relation_limit': 50,
}

BOUNDS = {
    'vector_top_k': (1, 20),
    'graph_relation_limit': (10, 200),
}

FIXED = {
    'graph_hops': '1–2',
    'rrf_k': 60,
}

_RUNTIME_FILE = 'retrieval-runtime.json'


def _runtime_path(root=None):
    if root is None:
        from ..core.config import get_settings
        root = get_settings().admin_ingestion_directory
    return Path(root) / _RUNTIME_FILE


def _validate(values):
    if not isinstance(values, dict):
        raise ValueError('RETRIEVAL_CONFIG_INVALID')
    cleaned = {}
    for key, (lo, hi) in BOUNDS.items():
        raw = values.get(key, DEFAULTS[key])
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f'RETRIEVAL_PARAM_INVALID:{key}')
        if raw < lo or raw > hi:
            raise ValueError(f'RETRIEVAL_PARAM_OUT_OF_RANGE:{key}')
        cleaned[key] = raw
    return cleaned


def runtime_retrieval_config(root=None):
    bounds_view = {k: {'min': lo, 'max': hi} for k, (lo, hi) in BOUNDS.items()}
    try:
        path = _runtime_path(root)
        if path.is_file():
            raw = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(raw, dict) and isinstance(raw.get('values'), dict):
                vals = _validate(raw['values'])
                is_default = vals == DEFAULTS
                return {
                    'values': vals,
                    'defaults': dict(DEFAULTS),
                    'bounds': bounds_view,
                    'fixed': dict(FIXED),
                    'source': 'default' if is_default else 'runtime',
                    'updated_at': raw.get('updated_at'),
                    'updated_by': raw.get('updated_by'),
                    'reason': raw.get('reason') or '',
                }
    except Exception:
        pass
    return {
        'values': dict(DEFAULTS),
        'defaults': dict(DEFAULTS),
        'bounds': bounds_view,
        'fixed': dict(FIXED),
        'source': 'default',
        'updated_at': None,
        'updated_by': None,
        'reason': '',
    }


def save_runtime_retrieval_config(values, *, actor, reason='', root=None):
    cleaned = _validate(values)
    path = _runtime_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'values': cleaned,
        'updated_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'updated_by': str(actor),
        'reason': (reason or '').strip()[:500],
    }
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)
    return runtime_retrieval_config(root)
