"""Use cases for document ingestion and inspection."""

import json
import hashlib
from pathlib import Path

from ..core.config import Settings
from . import repository
from .chunking import Page, build_chunks, extract_pages
from .embeddings import EmbeddingService
from .json_ingest import financial_json_to_pages, generic_json_to_pages, is_normalized_financial_payload
from .schemas import ChunkDetailOut, DocumentOut, TraceWordOut, VocabResponse, VocabRowOut
from .text_analysis import (
    idf_weights,
    term_frequencies,
    tokenize_with_trace,
    top_terms_for_chunk,
)

class DocumentFailure(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def _ingest_pages(
    get_pool,
    pages: list[Page],
    filename: str,
    source_bytes: bytes,
    file_type: str,
    doc_type: str,
    settings: Settings,
    embedder: EmbeddingService,
    empty_error: str,
) -> DocumentOut:
    """Shared tail of the ingestion pipeline (chunk -> embed -> store) used by
    the PDF, JSON-upload and symbol-import entrypoints below, which only
    differ in how they produce `pages`."""
    raw_chunks = build_chunks(pages, settings.chunk_words, settings.chunk_stride)
    if not raw_chunks:
        raise DocumentFailure(status_code=422, detail=empty_error)

    chunk_texts = [c.text for c in raw_chunks]
    tf_list, df, _ttf = term_frequencies(chunk_texts)

    # Ranking now comes from BAAI/bge-m3 dense embeddings (ADR04), not TF-IDF.
    embeddings = embedder.embed_texts(chunk_texts)

    rows = []
    total_tokens = 0
    for index, (chunk, tf, vector) in enumerate(zip(raw_chunks, tf_list, embeddings)):
        token_count = sum(tf.values())
        total_tokens += token_count
        rows.append(
            {
                "chunk_index": index,
                "page": chunk.page,
                "text": chunk.text,
                "token_count": token_count,
                "char_start": chunk.char_start,
                "char_end": chunk.char_end,
                "content_hash": hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
                "embedding": vector,
            }
        )
    async with get_pool().acquire() as connection, connection.transaction():
        index_version_id = await repository.ensure_index_version(
            connection,
            settings.chunk_words,
            settings.chunk_words - settings.chunk_stride,
            settings.embedding_model_ref,
        )
        document_id = await repository.create_document(
            connection,
            filename,
            len(pages),
            file_type,
            len(source_bytes),
            hashlib.sha256(source_bytes).hexdigest(),
            doc_type,
        )
        from .upload_source import store_upload_source
        symbol = None
        if file_type == 'JSON' and doc_type == 'FINANCIAL_JSON':
            data = json.loads(source_bytes)
            symbol = data.get('symbol') or Path(filename).stem.upper()
        source_id = await store_upload_source(connection, source_bytes, file_type, doc_type, symbol)
        locator = {'schema_version': 'upload-source-v1', 'source_table': 'raw_payloads',
                   'source_id': source_id, 'chunk_size': settings.chunk_words,
                   'chunk_overlap': settings.chunk_words - settings.chunk_stride}
        for row in rows:
            row["locator_json"] = locator
        await repository.insert_chunks(connection, document_id, index_version_id, rows)

    return DocumentOut(
        id=document_id,
        filename=filename,
        page_count=len(pages),
        chunk_count=len(raw_chunks),
        vocab_size=len(df),
        total_tokens=total_tokens,
    )


async def upload_document(pdf_bytes: bytes, filename: str, settings: Settings, embedder: EmbeddingService, get_pool) -> DocumentOut:
    pages = extract_pages(pdf_bytes)
    return await _ingest_pages(
        get_pool,
        pages,
        filename,
        pdf_bytes,
        "PDF",
        "USER_UPLOAD",
        settings,
        embedder,
        empty_error="No extractable text found in this PDF (it may be a scanned image without OCR).",
    )


async def upload_json_document(raw_bytes: bytes, filename: str, settings: Settings, embedder: EmbeddingService, get_pool) -> DocumentOut:
    """Normalize a JSON upload and ingest its source and chunks."""
    try:
        data = json.loads(raw_bytes)
    except json.JSONDecodeError as exc:
        raise DocumentFailure(status_code=400, detail=f"Invalid JSON: {exc}") from None

    is_financial_payload = is_normalized_financial_payload(data)
    if is_financial_payload:
        pages = financial_json_to_pages(data.get("symbol") or "UNKNOWN", data)
    else:
        pages = generic_json_to_pages(data)

    return await _ingest_pages(
        get_pool,
        pages,
        filename,
        raw_bytes,
        "JSON",
        "FINANCIAL_JSON" if is_financial_payload else "USER_UPLOAD",
        settings,
        embedder,
        empty_error="No records found in this JSON payload.",
    )


async def import_symbol(symbol: str, settings: Settings, embedder: EmbeddingService, get_pool) -> DocumentOut:
    """Ingest one of data_pipeline's pre-scraped data/normalized/{SYMBOL}.json
    files directly from disk, without requiring a manual upload."""
    symbol = symbol.upper()
    path = Path(settings.financial_data_dir) / f"{symbol}.json"
    if not path.exists():
        raise DocumentFailure(
            status_code=404,
            detail=f"No normalized data file found for symbol '{symbol}' (expected {path}).",
        )

    source_bytes = path.read_bytes()
    data = json.loads(source_bytes)
    pages = financial_json_to_pages(symbol, data)
    return await _ingest_pages(
        get_pool,
        pages,
        path.name,
        source_bytes,
        "JSON",
        "FINANCIAL_JSON",
        settings,
        embedder,
        empty_error=f"'{symbol}' normalized data file has no price/financial records.",
    )


async def get_chunk_details(document_id: str, settings: Settings, get_pool) -> list[ChunkDetailOut]:
    pool = get_pool()
    document = await repository.get_document(pool, document_id)
    if document is None:
        raise DocumentFailure(status_code=404, detail="Document not found.")

    index_version_id = repository.index_for_document(
        document,
        settings.chunk_words,
        settings.chunk_words - settings.chunk_stride,
        settings.embedding_model_ref,
    )
    chunk_rows = await repository.get_chunks(pool, document_id, index_version_id)
    chunk_texts = [row["text"] for row in chunk_rows]
    tf_list, df, _ttf = term_frequencies(chunk_texts)
    idf = idf_weights(df, doc_count=len(chunk_texts))

    out: list[ChunkDetailOut] = []
    for row, tf in zip(chunk_rows, tf_list):
        out.append(
            ChunkDetailOut(
                index=row["chunk_index"],
                page=row["page"],
                text=row["text"],
                word_count=len(row["text"].split()),
                token_count=row["token_count"],
                unique_count=len(tf),
                top_terms=top_terms_for_chunk(tf, idf),
                trace=[
                    TraceWordOut(word=t.word, kept=t.kept, reason=t.reason)
                    for t in tokenize_with_trace(row["text"])
                ],
            )
        )
    return out


async def get_vocab(document_id: str, q: str | None, limit: int, settings: Settings, get_pool) -> VocabResponse:
    pool = get_pool()
    document = await repository.get_document(pool, document_id)
    if document is None:
        raise DocumentFailure(status_code=404, detail="Document not found.")

    index_version_id = repository.index_for_document(
        document,
        settings.chunk_words,
        settings.chunk_words - settings.chunk_stride,
        settings.embedding_model_ref,
    )
    chunk_rows = await repository.get_chunks(pool, document_id, index_version_id)
    chunk_texts = [row["text"] for row in chunk_rows]
    _tf_list, df, ttf = term_frequencies(chunk_texts)
    idf = idf_weights(df, doc_count=len(chunk_texts))

    needle = (q or "").strip().lower()
    tokens = [t for t in df.keys() if not needle or needle in t]
    tokens.sort(key=lambda t: df[t], reverse=True)
    truncated = len(tokens) > limit
    tokens = tokens[:limit]

    return VocabResponse(
        vocab_size=len(df),
        truncated=truncated,
        rows=[
            VocabRowOut(
                token=t,
                document_frequency=df[t],
                total_frequency=ttf[t],
                idf=idf.get(t, 0.0),
            )
            for t in tokens
        ],
    )
