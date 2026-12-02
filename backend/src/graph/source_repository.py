"""Read document source metadata for graph evidence."""
import uuid

from ..core.db import get_pool


async def lookup_sources(chunk_ids: list[str]) -> dict[str, dict]:
    ids = []
    for chunk_id in chunk_ids:
        try:
            ids.append(uuid.UUID(chunk_id))
        except ValueError:
            continue  # PDF-fixture chunk IDs have no DB row; reported as DOCUMENT_NOT_FOUND
    if not ids:
        return {}
    rows = await get_pool().fetch(
        """SELECT t.chunk_id::text AS chunk_id, d.doc_type, d.title, d.source_url
           FROM text_chunks t JOIN documents d USING (document_id)
           WHERE t.chunk_id = ANY($1::uuid[])""", ids)
    return {row["chunk_id"]: dict(row) for row in rows}
