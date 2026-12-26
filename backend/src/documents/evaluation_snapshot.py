"""Immutable H80 text payloads, checked before reusing their existing vectors."""
import hashlib

from .chunk_reconstruction import ReconstructionError
from .shared_source import envelope, read_envelope


def make_snapshot(row):
    locator = {key: value for key, value in row['locator'].items()
               if key not in {'source_file', 'ocr_file'}}
    locator.update(source_table='raw_payloads', source_id=row['id'], symbol=row['symbol'],
                   row_keys=[row['id']], section=locator.get('section') or row['kind'])
    data = {'schema_version': 'finmind-h80-snapshot-v1', 'locator': locator, 'text': row['text'],
            'source_sha256': row['source_sha256'], 'content_sha256': row['content_sha256']}
    if hashlib.sha256(row['text'].encode('utf-8')).hexdigest() != row['content_sha256']:
        raise ValueError('H80_CONTENT_HASH_MISMATCH')
    binding = envelope('finmind:evaluation-h80:chunk:' + row['id'], data)
    return binding, {**locator, 'h80_snapshot': {k: binding[k] for k in ('payload_id', 'source_uri', 'sha256')}}


async def resolve_snapshot(conn, locator, content_hash, cache):
    binding = locator['h80_snapshot']
    try:
        if binding['source_uri'] != 'finmind:evaluation-h80:chunk:' + locator['source_id']:
            raise ValueError
        key = ('evaluation-snapshot', binding['payload_id'], binding['sha256'])
        if key not in cache:
            cache[key] = await read_envelope(conn, binding['source_uri'], binding, cache)
        payload = cache[key]
        saved_locator = {k: v for k, v in locator.items() if k != 'h80_snapshot'}
        if (payload['schema_version'] != 'finmind-h80-snapshot-v1' or payload['locator'] != saved_locator
                or payload['content_sha256'] != content_hash.strip()
                or hashlib.sha256(payload['text'].encode('utf-8')).hexdigest() != content_hash.strip()):
            raise ValueError
        return payload['text']
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ReconstructionError('H80_SNAPSHOT_MISMATCH', 'Frozen evaluation evidence differs') from exc
