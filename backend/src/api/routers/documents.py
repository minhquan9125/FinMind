from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile

from ...auth.authorization import READ_ROLES, WRITE_ROLES, require_roles
from ...core.config import Settings, get_settings
from ...core.db import get_pool
from ...documents import application
from ...documents.application import DocumentFailure
from ...documents.embeddings import EmbeddingService, get_embedding_service
from ...documents.schemas import ChunkDetailOut, DocumentOut, VocabResponse

router = APIRouter(prefix="/api/documents", tags=["documents"])



async def _execute(use_case, *args):
    try:
        return await use_case(*args)
    except DocumentFailure as exc:
        raise HTTPException(exc.status_code, exc.detail) from None


@router.post("", response_model=DocumentOut, dependencies=[Depends(require_roles(*WRITE_ROLES))])
async def upload_document(
    file: UploadFile,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> DocumentOut:
    if file.content_type not in ("application/pdf", "application/x-pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    return await _execute(application.upload_document, await file.read(), file.filename or "document.pdf", settings, embedder, get_pool)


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
    return await _execute(application.upload_json_document, await file.read(), filename, settings, embedder, get_pool)


@router.post("/import-symbol/{symbol}", response_model=DocumentOut, dependencies=[Depends(require_roles(*WRITE_ROLES))])
async def import_symbol(
    symbol: str,
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingService = Depends(get_embedding_service),
) -> DocumentOut:
    """Ingest one of data_pipeline's pre-scraped data/normalized/{SYMBOL}.json
    files directly from disk, without requiring a manual upload."""
    return await _execute(application.import_symbol, symbol, settings, embedder, get_pool)


@router.get("/{document_id}/chunks", response_model=list[ChunkDetailOut], dependencies=[Depends(require_roles(*READ_ROLES))])
async def get_chunk_details(
    document_id: str,
    settings: Settings = Depends(get_settings),
) -> list[ChunkDetailOut]:
    return await _execute(application.get_chunk_details, document_id, settings, get_pool)


@router.get("/{document_id}/vocab", response_model=VocabResponse, dependencies=[Depends(require_roles(*READ_ROLES))])
async def get_vocab(
    document_id: str,
    q: str | None = Query(default=None, description="Filter tokens containing this substring"),
    limit: int = Query(default=300, le=1000),
    settings: Settings = Depends(get_settings),
) -> VocabResponse:
    return await _execute(application.get_vocab, document_id, q, limit, settings, get_pool)
