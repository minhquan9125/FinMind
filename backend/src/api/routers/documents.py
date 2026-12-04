"""Document upload/processing and chunk/vocabulary inspection endpoints."""

import json
import hashlib
from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool

from ...auth.authorization import READ_ROLES, WRITE_ROLES, require_roles
from ...core.config import Settings, get_settings
from ...core.db import get_pool
from ...documents import repository
from ...documents.chunking import Page, build_chunks, extract_pages
from ...documents.embeddings import EmbeddingService, get_embedding_service
from ...documents.json_ingest import financial_json_to_pages, generic_json_to_pages, is_normalized_financial_payload
from ...documents.schemas import ChunkDetailOut, DocumentOut, TraceWordOut, VocabResponse, VocabRowOut
from ...documents.text_analysis import (
    idf_weights,
    term_frequencies,
    tokenize_with_trace,
    top_terms_for_chunk,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_JSON_DEPTH = 32
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9]{1,10}$")


async def _read_upload_bounded(file: UploadFile, max_bytes: int | None = None) -> bytes:
    """Read an upload in chunks so oversized files abort with 413 before exhausting memory."""
    limit = MAX_UPLOAD_BYTES if max_bytes is None else max_bytes
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = await file.read(min(1024 * 1024, max(1, limit + 1)))
        if not piece:
            break
        total += len(piece)
        if total > limit:
            mb = limit // (1024 * 1024)
            label = f"{mb} MB" if mb >= 1 else f"{limit} bytes"
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded file exceeds the {label} limit.",
            )
        chunks.append(piece)
    return b"".join(chunks)


def _validate_json_depth(value, *, max_depth: int = MAX_JSON_DEPTH) -> None:
    stack = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise HTTPException(status_code=400, detail="JSON nesting depth exceeds maximum limit.")
        if isinstance(current, dict):
            for child in current.values():
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                if isinstance(child, (dict, list)):
                    stack.append((child, depth + 1))


async def _ingest_pages(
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
        raise HTTPException(status_code=422, detail=empty_error)

    chunk_texts = [c.text for c in raw_chunks]
    tf_list, df, _ttf = term_frequencies(chunk_texts)

    # Ranking now comes from BAAI/bge-m3 dense embeddings (ADR04), not TF-IDF.
    embeddings = await run_in_threadpool(embedder.embed_texts, chunk_texts)

    pool = get_pool()
    index_version_id = await repository.ensure_index_version(
        pool,
        settings.chunk_words,
        settings.chunk_words - settings.chunk_stride,
        settings.embedding_model_ref,
    )
    document_id = await repository.create_document(
        pool,
        filename,
        len(pages),
        file_type,
        len(source_bytes),
        hashlib.sha256(source_bytes).hexdigest(),
        doc_type,
    )
    from ...documents.upload_source import store_upload_source
    symbol = None
    if file_type == 'JSON' and doc_type == 'FINANCIAL_JSON':
        data = json.loads(source_bytes)
        symbol = data.get('symbol') or Path(filename).stem.upper()
    source_id = await store_upload_source(pool, source_bytes, file_type, doc_type, symbol)
    locator = {'schema_version': 'upload-source-v1', 'source_table': 'raw_payloads',
               'source_id': source_id, 'chunk_size': settings.chunk_words,
               'chunk_overlap': settings.chunk_words - settings.chunk_stride}
    rows = []
    total_tokens = 0
    for index, (chunk, tf, vector) in enumerate(zip(raw_chunks, tf_list, embeddings)):
        token_count = sum(tf.values())
        total_tokens += token_count
        rows.append(
            {
                "chunk_index": index,
                "locator_json": locator,
                "page": chunk.page,
                "text": chunk.text,
                "token_count": token_count,
                "char_start": chunk.char_start,
                "char_end": chunk.char_end,
                "content_hash": hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
                "embedding": vector,
            }
        )
    await repository.insert_chunks(pool, document_id, index_version_id, rows)

    return DocumentOut(
        id=document_id,
        filename=filename,
        page_count=len(pages),
        chunk_count=len(raw_chunks),
        vocab_size=len(df),
        total_tokens=total_tokens,
    )


@router.post("", response_model=DocumentOut, dependencies=[Depends(require_roles(*WRITE_ROLES))])
async def upload_document(
    file: UploadFile,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> DocumentOut:
    if file.content_type not in ("application/pdf", "application/x-pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    pdf_bytes = await _read_upload_bounded(file)
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file header.")
    try:
        pages = await run_in_threadpool(extract_pages, pdf_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except Exception:
        raise HTTPException(status_code=400, detail="Unable to parse PDF file.") from None
    return await _ingest_pages(
        pages,
        file.filename or "document.pdf",
        pdf_bytes,
        "PDF",
        "USER_UPLOAD",
        settings,
        embedder,
        empty_error="No extractable text found in this PDF (it may be a scanned image without OCR).",
    )


@router.post("/json", response_model=DocumentOut, dependencies=[Depends(require_roles(*WRITE_ROLES))])
async def upload_json_document(
    file: UploadFile,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> DocumentOut:
    """Upload an arbitrary JSON file. Payloads matching the data_pipeline
    normalized financial schema (data/normalized/{SYMBOL}.json) get readable
    per-period/per-month chunks; anything else falls back to a generic
    record-based flattening (see json_ingest.py)."""
    filename = file.filename or "document.json"
    if not (filename.endswith(".json") or file.content_type in ("application/json", "text/json")):
        raise HTTPException(status_code=400, detail="Only JSON files are supported.")

    raw_bytes = await _read_upload_bounded(file)
    try:
        data = json.loads(raw_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from None
    _validate_json_depth(data)

    is_financial_payload = is_normalized_financial_payload(data)
    if is_financial_payload:
        pages = financial_json_to_pages(data.get("symbol") or "UNKNOWN", data)
    else:
        pages = generic_json_to_pages(data)

    return await _ingest_pages(
        pages,
        filename,
        raw_bytes,
        "JSON",
        "FINANCIAL_JSON" if is_financial_payload else "USER_UPLOAD",
        settings,
        embedder,
        empty_error="No records found in this JSON payload.",
    )


@router.post("/import-symbol/{symbol}", response_model=DocumentOut, dependencies=[Depends(require_roles(*WRITE_ROLES))])
async def import_symbol(
    symbol: str,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> DocumentOut:
    """Ingest one of data_pipeline's pre-scraped data/normalized/{SYMBOL}.json
    files directly from disk, without requiring a manual upload."""
    if not _SYMBOL_RE.fullmatch(symbol or ""):
        raise HTTPException(status_code=400, detail="Invalid stock symbol.")
    symbol = symbol.upper()
    base_dir = Path(settings.financial_data_dir).resolve()
    candidate = base_dir / f"{symbol}.json"
    if candidate.is_symlink():
        raise HTTPException(status_code=400, detail="Invalid stock symbol.")
    path = candidate.resolve()
    if path.parent != base_dir or not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"No normalized data file found for symbol '{symbol}'.",
        )

    source_bytes = path.read_bytes()
    data = json.loads(source_bytes)
    pages = financial_json_to_pages(symbol, data)
    return await _ingest_pages(
        pages,
        path.name,
        source_bytes,
        "JSON",
        "FINANCIAL_JSON",
        settings,
        embedder,
        empty_error=f"'{symbol}' normalized data file has no price/financial records.",
    )


@router.get("/{document_id}/chunks", response_model=list[ChunkDetailOut], dependencies=[Depends(require_roles(*READ_ROLES))])
async def get_chunk_details(
    document_id: str,
    settings: Settings = Depends(get_settings),
) -> list[ChunkDetailOut]:
    pool = get_pool()
    document = await repository.get_document(pool, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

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


@router.get("/{document_id}/vocab", response_model=VocabResponse, dependencies=[Depends(require_roles(*READ_ROLES))])
async def get_vocab(
    document_id: str,
    q: str | None = Query(default=None, max_length=200, description="Filter tokens containing this substring"),
    limit: int = Query(default=300, ge=1, le=1000),
    settings: Settings = Depends(get_settings),
) -> VocabResponse:
    pool = get_pool()
    document = await repository.get_document(pool, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")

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
