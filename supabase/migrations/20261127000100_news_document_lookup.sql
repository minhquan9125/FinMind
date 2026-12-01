-- Supports the bounded news feed's publication-date lookup. Existing position
-- indexes start with index_version_id and cannot serve document-only lookups.
CREATE INDEX IF NOT EXISTS idx_text_chunks_document_current
 ON public.text_chunks(document_id, chunk_index, chunk_id)
 WHERE superseded_at IS NULL;
