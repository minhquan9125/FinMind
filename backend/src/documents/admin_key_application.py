"""Use cases for configuring and verifying model provider credentials."""
import asyncio

from .admin_application import AdminFailure, audit_operator_action


def _key_store(get_settings):
    from ..b1_answering.providers.key_store import KeyStore
    settings = get_settings()
    return KeyStore(settings.admin_ingestion_directory, settings.gemini_keys_secret.get_secret_value())


def _env_keys(get_settings):
    from ..b1_answering.providers.key_pool import parse_keys
    settings = get_settings()
    return parse_keys(settings.gemini_api_key.get_secret_value(), settings.gemini_api_keys.get_secret_value())


def _env_key_fingerprints(get_settings):
    from ..b1_answering.providers.key_store import fingerprint
    return {fingerprint(k) for k in _env_keys(get_settings)}


def _key_error(exc):
    code = str(exc)
    status = {'KEY_NOT_FOUND': 404, 'KEY_STORE_DISABLED': 503}.get(code, 422 if code in ('KEY_FORMAT_INVALID', 'KEY_LABEL_INVALID') else 409)
    raise AdminFailure(status, detail=code) from None


def _key_view(get_settings):
    from ..b1_answering.providers.key_pool import active_status
    from ..b1_answering.providers.key_store import MAX_KEYS, env_key_id, fingerprint
    store = _key_store(get_settings)
    switched_off = store.disabled_env()
    # Keys in .env, including the ones switched off (those are no longer in the rotation list).
    env = [{'id': env_key_id(k), 'position': number, 'last4': k[-4:], 'enabled': fingerprint(k) not in switched_off}
           for number, k in enumerate(_env_keys(get_settings), 1)]
    return {**active_status(), 'env': env, 'managed': store.list() if store.usable else [],
            'store': {'usable': store.usable, 'limit': MAX_KEYS}}


async def gemini_keys(get_settings):
    """Key rotation state and the keys managed on the admin page. Never returns a key."""
    return await asyncio.to_thread(_key_view, get_settings)


async def add_gemini_key(data, actor, get_settings, queue):
    """Add a key. It is checked with Google first (no content is generated), then stored encrypted."""
    from ..b1_answering.providers.gemini import probe_key
    from ..b1_answering.providers.key_pool import active_status
    from ..b1_answering.providers.key_store import LABEL_FORMAT, refresh_active_source, validate_key
    label, key = data.get('label'), data.get('key')
    store = _key_store(get_settings)
    try:
        if not store.usable: raise ValueError('KEY_STORE_DISABLED')
        validate_key(key)
        if not isinstance(label, str) or not LABEL_FORMAT.fullmatch(label.strip()): raise ValueError('KEY_LABEL_INVALID')
    except ValueError as exc:
        _key_error(exc)
    outcome = await probe_key(key.strip())
    if outcome == 'INVALID':
        raise AdminFailure(409, detail='KEY_REJECTED')
    try:
        item = await asyncio.to_thread(lambda: store.add(label, key, str(actor),
                                                        verified=outcome in ('OK', 'QUOTA'), extra_fingerprints=_env_key_fingerprints(get_settings)))
    except ValueError as exc:
        _key_error(exc)
    audit_operator_action(queue, str(actor), 'GEMINI_KEY_ADD', item['label'])
    refresh_active_source()
    return {'item': item, 'verification': outcome, 'restart_needed': not active_status()['configured']}


async def test_gemini_key(key_id, get_settings):
    """Ask Google whether a stored key still works. Reads the key inside the backend only."""
    from ..b1_answering.providers.gemini import probe_key
    store = _key_store(get_settings)
    secret = await asyncio.to_thread(lambda: store.secret(str(key_id)))
    if secret is None:
        raise AdminFailure(404, detail='KEY_NOT_FOUND')
    outcome = await probe_key(secret)
    await asyncio.to_thread(lambda: store.mark_verified(str(key_id), outcome in ('OK', 'QUOTA')))
    return {'result': outcome}


async def toggle_env_gemini_key(env_id, data, actor, get_settings, queue):
    """Switch a key from backend/.env off or on without editing the file. The last working key cannot be switched off."""
    from ..b1_answering.providers.key_store import env_key_id, fingerprint, refresh_active_source
    if not isinstance(data.get('enabled'), bool):
        raise AdminFailure(422, detail='KEY_BODY_INVALID')
    keys = _env_keys(get_settings)
    target = next((k for k in keys if env_key_id(k) == env_id), None)
    if target is None:
        raise AdminFailure(404, detail='KEY_NOT_FOUND')
    store = _key_store(get_settings)

    def change():
        if not data['enabled']:
            switched_off = store.disabled_env()
            others = [k for k in keys if k != target and fingerprint(k) not in switched_off]
            if not others and not (store.active_keys()[0] if store.usable else []):
                raise ValueError('KEY_LAST_ACTIVE')
        store.set_env_enabled(fingerprint(target), data['enabled'], str(actor))
    try:
        await asyncio.to_thread(change)
    except ValueError as exc:
        _key_error(exc)
    audit_operator_action(queue, str(actor), 'GEMINI_ENV_KEY_ENABLE' if data['enabled'] else 'GEMINI_ENV_KEY_DISABLE',
                  f'.env …{target[-4:]}')
    refresh_active_source()
    return {'item': {'id': env_id, 'enabled': data['enabled']}}


async def toggle_gemini_key(key_id, data, actor, get_settings, queue):
    from ..b1_answering.providers.key_store import refresh_active_source
    if not isinstance(data.get('enabled'), bool):
        raise AdminFailure(422, detail='KEY_BODY_INVALID')
    try:
        item = await asyncio.to_thread(lambda: _key_store(get_settings).set_enabled(str(key_id), data['enabled']))
    except ValueError as exc:
        _key_error(exc)
    audit_operator_action(queue, str(actor), 'GEMINI_KEY_ENABLE' if data['enabled'] else 'GEMINI_KEY_DISABLE', item['label'])
    refresh_active_source()
    return {'item': item}


async def delete_gemini_key(key_id, actor, get_settings, queue):
    from ..b1_answering.providers.key_store import refresh_active_source
    try:
        label = await asyncio.to_thread(lambda: _key_store(get_settings).delete(str(key_id)))
    except ValueError as exc:
        _key_error(exc)
    audit_operator_action(queue, str(actor), 'GEMINI_KEY_DELETE', label)
    refresh_active_source()
    return {'deleted': True}
