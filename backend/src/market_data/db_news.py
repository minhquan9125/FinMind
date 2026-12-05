"""Latest market news already ingested into the database (the same NEWS documents the chat reads)."""
import asyncio
from urllib.parse import urlsplit

_SQL = """
WITH news AS MATERIALIZED (
    SELECT document_id, title, source_url, published_at::date::text AS published_at
    FROM documents
    WHERE doc_type = 'NEWS' AND coalesce(title, '') <> ''
)
SELECT d.document_id::text AS id, d.title, d.source_url,
       coalesce(d.published_at, dates.published_at) AS published_at
FROM news d
LEFT JOIN LATERAL (
    -- Backed by idx_text_chunks_document_current: one indexed chunk lookup,
    -- not a scan of the whole chunk table for every document.
    SELECT left(coalesce(t.locator_json->>'published_at',
                         t.locator_json->'admin_news_snapshot'->>'published_at'), 10) AS published_at
    FROM text_chunks t
    WHERE d.published_at IS NULL AND t.document_id = d.document_id
      AND t.superseded_at IS NULL
    ORDER BY t.chunk_index, t.chunk_id
    LIMIT 1
) dates ON true
ORDER BY published_at DESC NULLS LAST, d.document_id
LIMIT $1
"""


def to_article(row):
    url = row.get('source_url') or ''
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    is_cafef = host in ('cafef.vn', 'www.cafef.vn')
    is_fireant = host in ('fireant.vn', 'www.fireant.vn')
    safe = url if parsed.scheme == 'https' and (is_fireant or is_cafef) else None
    return {'id': row['id'], 'title': row['title'], 'description': '', 'url': safe,
            'published_at': row.get('published_at'), 'category': None, 'marker': 'uncheck',
            'source': 'cafef' if is_cafef else 'fireant', 'origin': 'database'}


async def recent_db_news(pool, limit):
    # Includes pool acquisition, so an exhausted pool cannot stall the panel.
    async with asyncio.timeout(3):
        async with pool.acquire() as conn:
            return [to_article(dict(row)) for row in await conn.fetch(_SQL, limit)]
