"""Batch immutable source reads during a full corpus verification.

Cached rows still pass the normal envelope, release and chunk hash checks.
The cache lives only for this verification, never across publications.
"""
import json
import uuid


async def prefetch_source_rows(conn, rows, cache):
    from .shared_source import read_release_root
    from .repository import V4_SHARED_INDEX_ID
    payload_ids, indices = set(), set()
    for row in rows:
        locator = row.get('locator_json') or {}
        if isinstance(locator, str): locator = json.loads(locator)
        if 'h80_snapshot' in locator:
            payload_ids.add(uuid.UUID(locator['h80_snapshot']['payload_id']))
        elif 'admin_news_snapshot' in locator:
            payload_ids.add(uuid.UUID(locator['admin_news_snapshot']['payload_id']))
        elif 'reconstruction' in locator and (
                row.get('chunker_version') == 'shared-source-v1' or
                (row.get('chunker_version') == 'db-corpus-v2' and
                 str(row.get('index_version_id')) == V4_SHARED_INDEX_ID)):
            indices.add(str(row['index_version_id']))
    for index in indices:
        root = await read_release_root(conn, index, cache)
        for member in root['sources']:
            binding = member.get('recipe', {}).get('binding', {})
            ident = member.get('payload_id') or binding.get('payload_id')
            if ident: payload_ids.add(uuid.UUID(ident))
    ids = sorted(payload_ids, key=str)
    uris = set()
    for offset in range(0, len(ids), 100):
        records = await conn.fetch('''SELECT payload_id::text,source_uri,sha256,payload
            FROM public.raw_payloads WHERE payload_id=ANY($1::uuid[])''', ids[offset:offset+100])
        for row in records:
            cache[('raw-payload', str(row['payload_id']))] = row
            uris.add(row['source_uri'])
    if uris:
        # Envelope verification also requires a unique URI, even if another
        # payload with that URI is outside this release's pinned IDs.
        counts = await conn.fetch('''SELECT source_uri,count(*) AS copies FROM public.raw_payloads
            WHERE source_uri=ANY($1::text[]) GROUP BY source_uri''', sorted(uris))
        for row in counts: cache[('raw-uri-count', row['source_uri'])] = row['copies']
