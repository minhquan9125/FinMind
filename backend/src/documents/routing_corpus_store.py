"""Reads of published corpus identity and coverage for Hybrid Router."""
from .admin_ingestion import Queue


def read_serving_corpus(directory, configured):
    return Queue(directory).serving_corpus(configured)


async def read_coverage_periods(pool, index_id, corpus_id, companies, document_types):
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            rows = await conn.fetch("""
                SELECT DISTINCT CASE WHEN d.doc_type='ANNUAL_REPORT'
                  THEN coalesce(p.period_code,t.locator_json->>'period_code',substring(d.title from '((19|20)[0-9]{2})$'))
                  ELSE coalesce(p.period_code,t.locator_json->>'period_code') END AS period
                FROM public.text_chunks t
                JOIN public.documents d USING(document_id)
                JOIN public.index_versions i USING(index_version_id)
                JOIN public.corpus_versions cv ON cv.index_version_id=i.index_version_id
                JOIN public.corpus_documents cd ON cd.corpus_version_id=cv.corpus_version_id
                  AND cd.document_id=d.document_id AND cd.document_hash=d.sha256
                LEFT JOIN public.companies c USING(company_id)
                LEFT JOIN public.reporting_periods p USING(period_id)
                WHERE ($1::uuid IS NULL OR i.index_version_id=$1::uuid) AND cv.corpus_version_id=$2::uuid
                  AND i.status='ACTIVE' AND cv.status='FROZEN' AND t.superseded_at IS NULL
                  AND coalesce(c.symbol,t.locator_json->>'symbol')=ANY($3::text[])
                  AND d.doc_type=ANY($4::text[])
            """, index_id, corpus_id, companies, document_types)
    return rows


async def read_active_corpus_index(pool, corpus_id):
    async with pool.acquire() as conn:
        return await conn.fetchval("""SELECT cv.index_version_id::text
            FROM corpus_versions cv JOIN index_versions i USING(index_version_id)
            WHERE cv.corpus_version_id=$1::uuid AND cv.status='FROZEN' AND i.status='ACTIVE'""",
            corpus_id)
