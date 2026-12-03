"""Seven-day rolling News retention; rebuild the serving corpus before purging.

Only NEWS documents and their derived rows are removed. Other document types,
financial observations, prices, users and chat records are never deleted.
Expired corpus/graph metadata is retired rather than silently rewriting a
previously frozen manifest. Queue digests remain as content-free tombstones
until a later source crawl supplies the original content again.
"""
from __future__ import annotations

import json
import uuid
from copy import deepcopy

DAYS = 7
LOCK_ID = 724071


async def archive_referenced_news(conn, chunk_ids=()):
    """Move referenced news into permanent citation storage before selecting TTL rows.

    The operator migration installs the archive tables with restrictive FKs.
    Missing archive infrastructure aborts retention instead of deleting evidence.
    Neo4j references are collected by the host before invoking this function.
    """
    ids=[uuid.UUID(str(value)) for value in dict.fromkeys(chunk_ids)]
    if not await conn.fetchval("SELECT to_regclass('public.citation_source_archive') IS NOT NULL"):
        raise RuntimeError('CITATION_ARCHIVE_MIGRATION_REQUIRED')
    result=await conn.execute('''WITH source_refs AS (
        SELECT unnest($1::uuid[]) chunk_id
        UNION SELECT chunk_id FROM public.evidence WHERE chunk_id IS NOT NULL
        UNION SELECT chunk_id FROM graph_metadata.source_chunks WHERE chunk_id IS NOT NULL
        UNION SELECT (r.a)[1]::uuid FROM research_chat.messages m
            CROSS JOIN LATERAL regexp_matches(m.payload::text,
                '([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})','g') r(a))
        INSERT INTO public.citation_source_archive(document_id,original_doc_type,archive_reason,source_sha256)
        SELECT DISTINCT d.document_id,d.doc_type,'GRAPH_OR_SAVED_EVIDENCE',btrim(d.sha256)
        FROM source_refs r JOIN public.text_chunks t USING(chunk_id)
        JOIN public.documents d USING(document_id) WHERE d.doc_type='NEWS'
        ON CONFLICT(document_id) DO NOTHING''',ids)
    await conn.execute('''UPDATE public.documents d SET doc_type='REFERENCE_SOURCE'
        FROM public.citation_source_archive a WHERE a.document_id=d.document_id AND d.doc_type='NEWS' ''')
    # Keep the normalized snapshots and any pinned source payload used by a recipe.
    await conn.execute('''WITH keys AS (
        SELECT DISTINCT t.locator_json->>'source_table' source_table,
            t.locator_json->>'source_id' source_id,
            t.locator_json->'reconstruction'->>'document_id' source_document
        FROM text_chunks t JOIN citation_source_archive a USING(document_id)),
        members AS (
            SELECT m FROM raw_payloads r CROSS JOIN LATERAL jsonb_array_elements(r.payload->'sources') m
            WHERE r.payload->>'schema_version'='finmind-shared-source-release-v1'),
        variants AS (SELECT m FROM members UNION ALL
            SELECT v FROM members CROSS JOIN LATERAL jsonb_array_elements(m->'alternatives') v),
        bindings AS (SELECT DISTINCT coalesce(v.m->>'payload_id',v.m->'recipe'->'binding'->>'payload_id') id
            FROM variants v JOIN keys k ON v.m->>'source_table'=k.source_table AND v.m->>'source_id'=k.source_id)
        INSERT INTO public.citation_source_payloads(payload_id)
        SELECT r.payload_id FROM raw_payloads r JOIN keys k
            ON r.payload->>'schema_version'='finmind-normalized-source-v1' AND r.payload->>'document_id'=k.source_document
        UNION SELECT r.payload_id FROM raw_payloads r JOIN keys k
            ON k.source_table='raw_payloads' AND k.source_id=r.payload_id::text
        UNION SELECT r.payload_id FROM raw_payloads r JOIN bindings b ON r.payload_id::text=b.id
        ON CONFLICT DO NOTHING''')
    return int(result.rsplit(' ',1)[-1])


async def candidates(conn):
    await conn.execute('''CREATE TEMP TABLE ttl_news_docs ON COMMIT DROP AS
        SELECT document_id FROM public.documents
        WHERE doc_type='NEWS' AND created_at < now()-interval '7 days'
          AND NOT EXISTS(SELECT 1 FROM public.citation_source_archive a WHERE a.document_id=documents.document_id) ''')
    await conn.execute('CREATE UNIQUE INDEX ON ttl_news_docs(document_id)')
    await conn.execute('''CREATE TEMP TABLE ttl_news_chunks ON COMMIT DROP AS
        SELECT t.chunk_id,t.index_version_id FROM public.text_chunks t
        JOIN ttl_news_docs x USING(document_id)''')
    await conn.execute('CREATE UNIQUE INDEX ON ttl_news_chunks(chunk_id)')
    await conn.execute('''CREATE TEMP TABLE ttl_news_extractions ON COMMIT DROP AS
        SELECT g.extraction_id,g.graph_version_id,g.neo4j_edge_key
        FROM public.graph_extractions g JOIN ttl_news_docs x USING(document_id)''')
    return dict(days=DAYS,
                documents=await conn.fetchval('SELECT count(*) FROM ttl_news_docs'),
                chunks=await conn.fetchval('SELECT count(*) FROM ttl_news_chunks'),
                extractions=await conn.fetchval('SELECT count(*) FROM ttl_news_extractions'))


async def filtered_release(conn, settings):
    from .corpus_manifest import read_manifest, register_manifest
    from .shared_source import read_release_root, envelope
    from .admin_ingestion import canonical
    pointer = await conn.fetchrow('SELECT * FROM public.admin_serving_corpus WHERE id=1 FOR UPDATE')
    if pointer is None:
        raise ValueError('SERVING_CORPUS_REQUIRED')
    base = pointer['index_version_id']
    affected = await conn.fetchval('SELECT EXISTS(SELECT 1 FROM ttl_news_chunks WHERE index_version_id=$1)',base)
    if not affected:
        return None
    root = deepcopy(dict(await read_release_root(conn, str(base), {})))
    target = uuid.uuid4()
    await conn.execute('''INSERT INTO public.index_versions
        (index_version_id,chunker_version,chunk_size,chunk_overlap,embedding_model,built_at,status)
        SELECT $1,chunker_version,chunk_size,chunk_overlap,embedding_model,now(),'BUILDING'
        FROM public.index_versions WHERE index_version_id=$2''',target,base)
    await conn.execute('''INSERT INTO public.text_chunks
        (chunk_id,document_id,index_version_id,chunk_index,page_number,section_label,
         token_count,char_start,char_end,content_hash,embedding,created_at,locator_json)
        SELECT md5('retention:'||$1::uuid::text||':'||t.chunk_id::text)::uuid,
         t.document_id,$1::uuid,t.chunk_index,t.page_number,t.section_label,t.token_count,
         t.char_start,t.char_end,t.content_hash,t.embedding,now(),t.locator_json
        FROM public.text_chunks t WHERE t.index_version_id=$2 AND t.superseded_at IS NULL
        AND NOT EXISTS(SELECT 1 FROM ttl_news_docs x WHERE x.document_id=t.document_id)''',target,base)
    manifest = await read_manifest(conn,str(target),source_index_id=str(base))
    await register_manifest(conn,manifest,'ttl7-'+str(target)[:20])
    cid = uuid.UUID(manifest['corpus_version_id'])
    for table,key in [('corpus_facts','observation_id'),('corpus_prices','price_id')]:
        await conn.execute(f'''INSERT INTO public.{table}(corpus_version_id,{key},value_hash)
            SELECT $1,{key},value_hash FROM public.{table} WHERE corpus_version_id=$2''',cid,pointer['corpus_version_id'])
    root.update(index_version_id=str(target),corpus_version_id=str(cid),
                registered_manifest_sha256=manifest['manifest_sha256'],
                source_index_version_id=root.get('source_index_version_id',str(base)))
    binding = envelope('finmind:shared-source-release:'+str(target),root)
    await conn.execute('''INSERT INTO public.raw_payloads(payload_id,source_uri,sha256,payload,stored_at)
        VALUES($1,$2,$3,$4::jsonb,now())''',uuid.UUID(binding['payload_id']),binding['source_uri'],binding['sha256'],canonical(root))
    # Build a verifiable cache while all source rows still exist. No embedding call.
    from ..vector_retrieval.backend import cache_verified_manifest
    from pathlib import Path
    cache = Path(settings.admin_ingestion_directory)/('retention-'+str(cid)+'.cache.json')
    await conn.execute("UPDATE public.index_versions SET status='ACTIVE' WHERE index_version_id=$1",target)
    await cache_verified_manifest(conn,manifest,cache)
    await conn.execute('''UPDATE public.admin_serving_corpus SET corpus_version_id=$1,
        index_version_id=$2,updated_at=now(),updated_by='news-retention-7d' WHERE id=1''',cid,target)
    return dict(corpus_id=str(cid),index_id=str(target),
                documents=manifest['manifest']['document_count'],chunks=manifest['manifest']['chunk_count'])


async def purge(conn):
    # Keep evidence/chat identity, but expired News no longer has a resolvable source.
    await conn.execute('''UPDATE public.evidence SET chunk_id=NULL
        WHERE chunk_id IN(SELECT chunk_id FROM ttl_news_chunks)''')
    await conn.execute('''UPDATE public.evidence SET extraction_id=NULL
        WHERE extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)''')
    graph_ids = [str(r[0]) for r in await conn.fetch('''SELECT DISTINCT graph_version_id FROM (
        SELECT graph_version_id FROM ttl_news_extractions
        UNION SELECT graph_version_id FROM graph_metadata.source_chunks
          WHERE chunk_id IN(SELECT chunk_id FROM ttl_news_chunks)) g WHERE graph_version_id IS NOT NULL''')]
    keys = [r[0] for r in await conn.fetch('SELECT neo4j_edge_key FROM ttl_news_extractions WHERE neo4j_edge_key IS NOT NULL')]
    ids = [str(r[0]) for r in await conn.fetch('SELECT extraction_id FROM ttl_news_extractions')]
    # Cross-database cleanup is an outbox, committed with the PostgreSQL purge.
    await conn.execute('''INSERT INTO public.news_retention_outbox(payload)
        VALUES($1::jsonb)''',json.dumps(dict(graph_ids=graph_ids,edge_keys=keys,extraction_ids=ids)))
    await conn.execute("UPDATE public.graph_versions SET status='RETIRED' WHERE graph_version_id=ANY($1::uuid[])",[uuid.UUID(x) for x in graph_ids])
    await conn.execute('''DELETE FROM graph_metadata.source_chunks WHERE chunk_id IN(SELECT chunk_id FROM ttl_news_chunks)
        OR extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)''')
    await conn.execute('DELETE FROM graph_metadata.reviews WHERE extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)')
    await conn.execute('DELETE FROM graph_metadata.assertions WHERE extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)')
    await conn.execute('DELETE FROM public.quarantine_records WHERE extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)')
    await conn.execute('DELETE FROM public.graph_extractions WHERE extraction_id IN(SELECT extraction_id FROM ttl_news_extractions)')
    await conn.execute("UPDATE public.index_versions SET status='RETIRED' WHERE index_version_id IN(SELECT index_version_id FROM ttl_news_chunks)")
    await conn.execute("UPDATE public.corpus_versions SET status='RETIRED' WHERE index_version_id IN(SELECT index_version_id FROM ttl_news_chunks)")
    await conn.execute('DELETE FROM public.corpus_documents WHERE document_id IN(SELECT document_id FROM ttl_news_docs)')
    await conn.execute('DELETE FROM public.text_chunks WHERE chunk_id IN(SELECT chunk_id FROM ttl_news_chunks)')
    await conn.execute('DELETE FROM public.documents WHERE document_id IN(SELECT document_id FROM ttl_news_docs)')
    # Public News is a separate ingestion path; pin retirement of any remaining sources.
    news_deleted = await conn.execute('''DELETE FROM public.news_articles n
        WHERE coalesce(n.crawled_at,n.created_at)<now()-interval '7 days'
        AND NOT EXISTS(SELECT 1 FROM public.text_chunks t WHERE t.locator_json->>'source_table'='news_articles'
            AND t.locator_json->>'source_id'=n.article_id::text)''')
    # Admin snapshot bodies have no shared financial/price content. Never remove mixed payloads.
    snapshots_deleted = await conn.execute('''DELETE FROM public.raw_payloads r
        WHERE r.payload->>'schema_version'='admin-news-snapshot-v1'
        AND r.stored_at<now()-interval '7 days'
        AND NOT EXISTS(SELECT 1 FROM public.citation_source_payloads a WHERE a.payload_id=r.payload_id)
        AND NOT EXISTS(SELECT 1 FROM public.text_chunks t WHERE t.locator_json->>'source_table'='raw_payloads'
            AND t.locator_json->>'source_id'=r.payload_id::text)
        AND NOT EXISTS(SELECT 1 FROM public.financial_reports f WHERE f.payload_id=r.payload_id)
        AND NOT EXISTS(SELECT 1 FROM public.news_articles n WHERE n.payload_id=r.payload_id)
        AND NOT EXISTS(SELECT 1 FROM public.quarantine_records q WHERE q.payload_id=r.payload_id)''')
    await conn.execute('''UPDATE admin_ops.articles SET status='DELETED',payload='{"deleted":true,"reason":"NEWS_RETENTION_7D"}'::jsonb
        WHERE created_at<now()-interval '7 days' AND status<>'DELETED' ''')
    return dict(news_rows=news_deleted,snapshots=snapshots_deleted)


async def run(conn, settings, *, apply=False):
    async with conn.transaction():
        if not await conn.fetchval('SELECT pg_try_advisory_xact_lock($1)',LOCK_ID):
            return dict(skipped='RETENTION_ALREADY_RUNNING')
        await conn.execute("SET LOCAL lock_timeout='15s'")
        await conn.execute("SET LOCAL statement_timeout='180s'")
        if apply:await archive_referenced_news(conn)
        report = await candidates(conn)
        if not apply:
            return dict(report,applied=False)
        await conn.execute('''CREATE TABLE IF NOT EXISTS public.news_retention_outbox(
            id bigserial PRIMARY KEY,payload jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
            completed_at timestamptz)''')
        report['release'] = await filtered_release(conn,settings)
        report.update(await purge(conn),applied=True)
        # The source rows supporting non-News chunks must still reconstruct exactly.
        if report['release']:
            from .corpus_manifest import read_manifest
            verified = await read_manifest(conn,report['release']['index_id'])
            if verified['corpus_version_id'] != report['release']['corpus_id']:
                raise ValueError('RETENTION_MANIFEST_CHANGED_AFTER_PURGE')
        return report
