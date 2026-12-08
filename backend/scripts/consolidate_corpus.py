"""Consolidate all non-News sources and retain News for seven days only.

Old unreferenced vectors are duplicate storage. Referenced source anchors remain
until chat/graph consumers no longer need their identities. No verification
status is a deletion filter. The whole PostgreSQL change is transactional.
"""
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import itertools
import json
import resource
from pathlib import Path
import sys
import uuid

if (Path(__file__).resolve().parents[1]/'src').exists():
 sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def progress(event,**data):print(json.dumps(dict(event=event,peak_rss_mb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1),**data)),flush=True)


async def consolidate(conn,settings,apply):
 from src.documents.shared_source import read_release_root,envelope
 from src.documents.repository import resolve_result_rows
 from src.documents.corpus_manifest import build_manifest,register_manifest
 from src.documents.admin_ingestion import canonical
 from src.vector_retrieval.backend import cache_verified_manifest
 from src.documents.news_retention import candidates,purge,LOCK_ID,archive_referenced_news
 async with conn.transaction():
  await conn.execute('SELECT pg_advisory_xact_lock($1)',LOCK_ID)
  await conn.execute("SET LOCAL statement_timeout='180s'")
  await conn.execute("SET LOCAL lock_timeout='15s'")
  reference_file=Path(settings.admin_ingestion_directory)/'neo4j-retention-reference-uuids.json'
  if not reference_file.exists():raise ValueError('NEO4J_CITATION_REFERENCES_REQUIRED')
  archived_citations=await archive_referenced_news(conn,json.loads(reference_file.read_text())) if apply else 0
  pointer=await conn.fetchrow('SELECT * FROM public.admin_serving_corpus WHERE id=1 FOR UPDATE')
  base=pointer['index_version_id'];target=uuid.uuid4()
  if pointer['updated_by']=='keep-non-news-retention-7d':
   expired=await conn.fetchval("SELECT EXISTS(SELECT 1 FROM public.documents WHERE doc_type='NEWS' AND created_at<now()-interval '7 days')")
   missing=await conn.fetchval('''SELECT EXISTS(SELECT 1 FROM public.documents d WHERE d.doc_type<>'NEWS'
      AND NOT EXISTS(SELECT 1 FROM public.corpus_documents cd WHERE cd.corpus_version_id=$1 AND cd.document_id=d.document_id))''',pointer['corpus_version_id'])
   if not expired and not missing and not archived_citations:return dict(applied=False,skipped='CURRENT_ALREADY_CLEAN')
  before=dict(await conn.fetchrow('''SELECT
    (SELECT count(*) FROM public.documents WHERE doc_type<>'NEWS') documents,
    (SELECT count(*) FROM public.observations) observations,
    (SELECT count(*) FROM public.price_bars) prices,
    (SELECT count(*) FROM research_chat.messages) messages'''))
  progress('selecting_all_non_news',before=before)
  await conn.execute('''CREATE TEMP TABLE gc_kept ON COMMIT DROP AS
   SELECT DISTINCT ON(t.document_id,t.chunk_index) t.chunk_id,t.index_version_id,t.document_id,t.chunk_index,t.content_hash
   FROM public.text_chunks t JOIN public.documents d USING(document_id)
    JOIN public.index_versions i USING(index_version_id)
   WHERE t.index_version_id=$1 AND (d.doc_type<>'NEWS' OR d.created_at>=now()-interval '7 days')
   ORDER BY t.document_id,t.chunk_index,(t.index_version_id=$1) DESC,i.built_at DESC,t.chunk_id''',base)
  await conn.execute('CREATE UNIQUE INDEX ON gc_kept(chunk_id)')
  await conn.execute('CREATE UNIQUE INDEX ON gc_kept(document_id,chunk_index)')
  # Duplicate positions with different hashes must never be silently collapsed.
  conflicts=await conn.fetchval('''SELECT count(*) FROM public.text_chunks t JOIN public.documents d USING(document_id)
   JOIN gc_kept k ON k.document_id=t.document_id AND k.chunk_index=t.chunk_index
   WHERE t.index_version_id=$1 AND d.doc_type<>'NEWS' AND t.content_hash<>k.content_hash''',base)
  if conflicts:raise ValueError('CONFLICTING_NON_NEWS_VERSIONS_REQUIRE_SEPARATE_DOCUMENT_IDS')
  needed=await conn.fetch('''SELECT DISTINCT k.index_version_id,t.locator_json->>'source_table' source_table,
    t.locator_json->>'source_id' source_id FROM gc_kept k JOIN public.text_chunks t USING(chunk_id)
    WHERE t.locator_json ? 'reconstruction' AND NOT(t.locator_json ? 'admin_news_snapshot') ''')
  by_index={}
  for r in needed:by_index.setdefault(str(r['index_version_id']),set()).add((r['source_table'],r['source_id']))
  root=deepcopy(dict(await read_release_root(conn,str(base),{})))
  sources={};definitions={}
  for index,keys in by_index.items():
   origin=await read_release_root(conn,index,{})
   for key,value in origin.get('financial_definitions',{}).items():
    if key in definitions and definitions[key]!=value:raise ValueError('CONFLICTING_SOURCE_DEFINITIONS')
    definitions[key]=value
   for member in origin['sources']:
    key=(member['source_table'],member['source_id'])
    if key not in keys:continue
    saved=deepcopy(member)
    if saved.get('mode','').startswith('existing-') or saved.get('mode')=='profile-version-metadata':
     saved.pop('source_index_version_id',None)
    else:saved['source_index_version_id']=saved.get('source_index_version_id',origin.get('source_index_version_id',index))
    if key in sources and sources[key]!=saved:
     prior=sources[key]
     variants=list(prior['alternatives']) if prior.get('mode')=='consolidated-source-alternatives-v1' else [prior]
     incoming=saved['alternatives'] if saved.get('mode')=='consolidated-source-alternatives-v1' else [saved]
     for variant in incoming:
      if variant not in variants:variants.append(variant)
     sources[key]=dict(source_table=key[0],source_id=key[1],mode='consolidated-source-alternatives-v1',alternatives=variants)
    else:sources[key]=saved
   missing=keys-set(sources)
   if missing:raise ValueError('MISSING_IMMUTABLE_SOURCE_BINDING:'+str(sorted(missing)[:2]))
  root.update(index_version_id=str(target),
              source_index_version_id=root.get('source_index_version_id',str(base)),
              sources=list(sources.values()),financial_definitions=definitions,
              compaction={'schema_version':'finmind-corpus-compaction-v1',
                          'identity':'document-position-content-sha256',
                          'parent_index_version_id':str(base),
                          'parent_corpus_version_id':str(pointer['corpus_version_id'])})
  count=await conn.fetchval('SELECT count(*) FROM gc_kept')
  progress('sources_selected',chunks=count,source_bindings=len(sources),source_indexes=len(by_index))
  if not apply:return dict(applied=False,chunks=count,documents=before['documents'])
  await conn.execute('''INSERT INTO public.index_versions
   (index_version_id,chunker_version,chunk_size,chunk_overlap,embedding_model,built_at,status)
   SELECT $1,'shared-source-v1',chunk_size,chunk_overlap,embedding_model,now(),'BUILDING'
   FROM public.index_versions WHERE index_version_id=$2''',target,base)
  await conn.execute('''INSERT INTO public.text_chunks
   (chunk_id,document_id,index_version_id,chunk_index,page_number,section_label,token_count,
    char_start,char_end,content_hash,embedding,created_at,locator_json)
   SELECT md5('compact:'||$1::uuid::text||':'||t.document_id::text||':'||t.chunk_index::text||':'||btrim(t.content_hash::text))::uuid,
    t.document_id,$1,t.chunk_index,t.page_number,t.section_label,t.token_count,
    t.char_start,t.char_end,t.content_hash,t.embedding,now(),t.locator_json
   FROM public.text_chunks t JOIN gc_kept k USING(chunk_id)''',target)
  records=await conn.fetch('''SELECT d.document_id::text,d.sha256 AS document_hash,d.doc_type,d.title,
    d.external_id,d.source_url,t.chunk_id::text,t.index_version_id::text,t.chunk_index,
    t.content_hash,t.locator_json,vector_dims(t.embedding) dimensions,'shared-source-v1'::text chunker_version
    FROM public.text_chunks t JOIN public.documents d USING(document_id) WHERE t.index_version_id=$1
    ORDER BY t.document_id,t.chunk_index''',target)
  # Every returned body must verify against the pre-existing content hash.
  progress('verifying_source_bodies',chunks=len(records))
  materialized=[]
  done=0
  for document_id,group in itertools.groupby(records,key=lambda r:r['document_id']):
   # Release rendered PDFs and parsed source payloads after every document.
   # Keeping the entire imported source corpus in one cache exceeds VPS RAM.
   batch=list(group)
   resolved=await resolve_result_rows(conn,batch,source_cache={('shared-root',str(target)):root})
   for body in resolved:
    row=dict(body);row['chunk_text']=row.pop('text');materialized.append(row)
   done+=1
   if done%250==0:progress('source_documents_verified',documents=done,chunks=len(materialized))
  del resolved,records,batch
  retained=await conn.fetch('''SELECT document_id::text,sha256 document_hash,doc_type,title,external_id,source_url
    FROM public.documents WHERE doc_type<>'NEWS' ''')
  index=dict(await conn.fetchrow('''SELECT index_version_id::text,chunker_version,chunk_size,chunk_overlap,embedding_model
    FROM public.index_versions WHERE index_version_id=$1''',target))
  manifest=build_manifest(index,materialized,retained)
  del materialized
  await register_manifest(conn,manifest,'keepall-'+str(target)[:20])
  cid=uuid.UUID(manifest['corpus_version_id'])
  root.update(corpus_version_id=str(cid),registered_manifest_sha256=manifest['manifest_sha256'])
  binding=envelope('finmind:shared-source-release:'+str(target),root)
  await conn.execute('''INSERT INTO public.raw_payloads(payload_id,source_uri,sha256,payload,stored_at)
    VALUES($1,$2,$3,$4::jsonb,now())''',uuid.UUID(binding['payload_id']),binding['source_uri'],binding['sha256'],canonical(root))
  await read_release_root(conn,str(target),{})
  await conn.execute("UPDATE public.index_versions SET status='ACTIVE' WHERE index_version_id=$1",target)
  # A cache of tokens is a rebuildable artifact; source text remains canonical in PostgreSQL.
  cachepath=Path(settings.admin_ingestion_directory)/('corpus-'+str(cid)+'.json')
  await cache_verified_manifest(conn,manifest,cachepath)
  progress('verified_new_corpus',corpus_id=str(cid),chunks=count,documents=manifest['manifest']['document_count'])
  catalog_count=manifest['manifest']['document_count']
  active_source_keys=set(sources)
  del manifest,root,sources,definitions
  await conn.execute('''UPDATE public.admin_serving_corpus SET corpus_version_id=$1,index_version_id=$2,
    updated_by='keep-non-news-retention-7d',updated_at=now() WHERE id=1''',cid,target)
  # Carry any structured memberships before retiring old snapshots.
  for table,key in [('corpus_facts','observation_id'),('corpus_prices','price_id')]:
   await conn.execute(f'''INSERT INTO public.{table}(corpus_version_id,{key},value_hash)
    SELECT DISTINCT $1::uuid,{key},value_hash FROM public.{table} ON CONFLICT DO NOTHING''',cid)
  await conn.execute('''CREATE TABLE IF NOT EXISTS public.news_retention_outbox(
    id bigserial PRIMARY KEY,payload jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),completed_at timestamptz)''')
  expired=await candidates(conn)
  await conn.execute('''CREATE TEMP TABLE gc_news_payloads ON COMMIT DROP AS
    SELECT payload_id FROM public.news_articles WHERE coalesce(crawled_at,created_at)<now()-interval '7 days'
    UNION SELECT payload_id FROM public.raw_payloads WHERE payload->>'schema_version'='finmind-normalized-source-v1'
      AND payload->>'document_id' IN(SELECT document_id::text FROM ttl_news_docs)''')
  expired.update(await purge(conn))
  await conn.execute('''DELETE FROM public.graph_review_results
    WHERE candidate->>'document_id' IN(SELECT document_id::text FROM ttl_news_docs)''')
  # Erase only payloads identified as News, with no remaining relational consumer.
  guards='NOT EXISTS(SELECT 1 FROM public.citation_source_payloads a WHERE a.payload_id=r.payload_id) AND '+' AND '.join(f'NOT EXISTS(SELECT 1 FROM public.{table} x WHERE x.{key}=r.payload_id)' for table,key in [
    ('financial_reports','payload_id'),('price_bars','payload_id'),('market_index_bars','payload_id'),
    ('market_live_snapshots','payload_id'),('daily_market_activity','payload_id'),('news_articles','payload_id'),
    ('quarantine_records','payload_id'),('annual_reports','source_payload_id'),('annual_report_pages','source_payload_id')])
  await conn.execute('DELETE FROM public.raw_payloads r WHERE r.payload_id IN(SELECT payload_id FROM gc_news_payloads) AND '+guards)
  # Preserve only source anchors still referenced by saved chat, evidence or graph.
  await conn.execute('''CREATE TEMP TABLE gc_anchors(chunk_id uuid PRIMARY KEY) ON COMMIT DROP''')
  await conn.execute('''INSERT INTO gc_anchors SELECT chunk_id FROM public.evidence WHERE chunk_id IS NOT NULL
    UNION SELECT chunk_id FROM graph_metadata.source_chunks ON CONFLICT DO NOTHING''')
  graph_refs=Path(settings.admin_ingestion_directory)/'neo4j-retention-reference-uuids.json'
  uuids=[]
  if graph_refs.is_file():
   uuids=[uuid.UUID(x) for x in json.loads(graph_refs.read_text())]
   await conn.execute('''INSERT INTO gc_anchors SELECT chunk_id FROM public.text_chunks
     WHERE chunk_id=ANY($1::uuid[]) ON CONFLICT DO NOTHING''',uuids)
  await conn.execute('''INSERT INTO gc_anchors
    WITH body AS(SELECT payload::text s FROM research_chat.messages
      UNION ALL SELECT metadata::text||' '||turns::text FROM research_chat.conversations), ids AS(
      SELECT DISTINCT (r.a)[1]::uuid id FROM body CROSS JOIN LATERAL
       regexp_matches(lower(s),'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})','g')r(a))
    SELECT t.chunk_id FROM ids JOIN public.text_chunks t ON t.chunk_id=ids.id ON CONFLICT DO NOTHING''')
  # Preserve the transitive identities required by the older shared-copy
  # protocol. New compact identities are independently verifiable from source.
  await conn.execute('''WITH RECURSIVE lineage(chunk_id) AS(
     SELECT chunk_id FROM gc_anchors UNION
     SELECT p.chunk_id FROM lineage l JOIN public.text_chunks child USING(chunk_id)
      JOIN public.text_chunks p ON p.document_id=child.document_id AND p.chunk_index=child.chunk_index
       AND p.content_hash=child.content_hash AND p.locator_json=child.locator_json
       AND p.index_version_id<>child.index_version_id
       AND md5('shared:'||child.index_version_id::text||':'||p.chunk_id::text)::uuid=child.chunk_id)
     INSERT INTO gc_anchors SELECT chunk_id FROM lineage ON CONFLICT DO NOTHING''')
  # Revalidate the two source FKs once after bulk removal, instead of running
  # millions of per-row checks. DDL and data commit atomically; any failure
  # restores both original constraints and original data via transaction rollback.
  fks=await conn.fetch('''SELECT n.nspname,c.relname,p.conname,pg_get_constraintdef(p.oid) definition
    FROM pg_constraint p JOIN pg_class c ON c.oid=p.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE p.contype='f' AND p.confrelid='public.text_chunks'::regclass''')
  quote=lambda s:'"'+s.replace('"','""')+'"'
  for fk in fks:
   await conn.execute('ALTER TABLE '+quote(fk['nspname'])+'.'+quote(fk['relname'])+' DROP CONSTRAINT '+quote(fk['conname']))
  # Keep the previous full serving version as an active rollback snapshot
  # whenever it was not retired by 7-day News expiry; prune older versions.
  parent_corpus_id=pointer['corpus_version_id']
  keep_index_ids=[target]
  keep_corpus_ids=[cid]
  if base!=target and parent_corpus_id!=cid and await conn.fetchval('''SELECT EXISTS(
      SELECT 1 FROM public.index_versions iv
      JOIN public.corpus_versions cv ON cv.index_version_id=iv.index_version_id
      WHERE iv.index_version_id=$1 AND cv.corpus_version_id=$2
        AND iv.status='ACTIVE' AND cv.status='FROZEN')''',base,parent_corpus_id):
   keep_index_ids.append(base)
   keep_corpus_ids.append(parent_corpus_id)
  progress('bulk_old_vector_cleanup',preserved_reference_anchors=await conn.fetchval('SELECT count(*) FROM gc_anchors'),rollback_backup_kept=len(keep_index_ids)>1)
  await conn.execute("SET LOCAL statement_timeout='600s'")
  removed=await conn.execute('''DELETE FROM public.text_chunks t WHERE NOT(t.index_version_id=ANY($1::uuid[]))
    AND NOT EXISTS(SELECT 1 FROM gc_anchors a WHERE a.chunk_id=t.chunk_id)''',keep_index_ids,timeout=600)
  for fk in fks:
   await conn.execute('ALTER TABLE '+quote(fk['nspname'])+'.'+quote(fk['relname'])+' ADD CONSTRAINT '+quote(fk['conname'])+' '+fk['definition'],timeout=180)
  progress('old_vector_cleanup_completed',removed=removed,validated_source_fks=len(fks))
  await conn.execute("UPDATE public.index_versions SET status='ARCHIVED' WHERE NOT(index_version_id=ANY($1::uuid[]))",keep_index_ids)
  await conn.execute("UPDATE public.corpus_versions SET status='ARCHIVED' WHERE NOT(index_version_id=ANY($1::uuid[]))",keep_index_ids)
  await conn.execute('''DELETE FROM public.corpus_documents cd USING public.corpus_versions cv
    WHERE cd.corpus_version_id=cv.corpus_version_id AND NOT(cv.index_version_id=ANY($1::uuid[]))
    AND NOT EXISTS(SELECT 1 FROM public.text_chunks t WHERE t.index_version_id=cv.index_version_id
      AND t.document_id=cd.document_id)''',keep_index_ids)
  await conn.execute('DELETE FROM public.corpus_facts WHERE NOT(corpus_version_id=ANY($1::uuid[]))',keep_corpus_ids)
  await conn.execute('DELETE FROM public.corpus_prices WHERE NOT(corpus_version_id=ANY($1::uuid[]))',keep_corpus_ids)
  await conn.execute('''UPDATE admin_ops.jobs SET status='ARCHIVED'
    WHERE kind IN('INDEX','SHARED') AND status IN('ACTIVE','INDEXED') AND NOT(id=ANY($1::text[]))''',[str(i) for i in keep_index_ids])
  # Older imports can still be canonical sources for non-vectorized historical
  # reports. Their small registry rows must survive even without old vectors.
  await conn.execute('CREATE TEMP TABLE gc_source_metadata_indices(index_id uuid PRIMARY KEY) ON COMMIT DROP')
  await conn.execute('''INSERT INTO gc_source_metadata_indices
    SELECT index_version_id FROM public.index_versions WHERE index_version_id=ANY($1::uuid[])
    UNION SELECT index_version_id FROM public.corpus_versions WHERE corpus_version_id=ANY($1::uuid[])
    ON CONFLICT DO NOTHING''',uuids)
  origins=await conn.fetch('''SELECT r.payload->>'index_version_id' index_id,
     jsonb_agg(jsonb_build_array(m->>'source_table',m->>'source_id')) keys
    FROM public.raw_payloads r CROSS JOIN LATERAL jsonb_array_elements(r.payload->'sources')m
    WHERE r.payload->>'schema_version'='finmind-shared-source-release-v1'
     AND m->>'source_table'<>'news_articles' GROUP BY r.payload->>'index_version_id' ''')
  for origin in origins:
   keys=json.loads(origin['keys']) if isinstance(origin['keys'],str) else origin['keys']
   if any(tuple(key) not in active_source_keys for key in keys):
    await conn.execute('INSERT INTO gc_source_metadata_indices VALUES($1) ON CONFLICT DO NOTHING',uuid.UUID(origin['index_id']))
  # Delete empty old corpus/index records, preserving graph provenance and roots needed by anchors.
  await conn.execute('''DELETE FROM public.corpus_versions c WHERE c.corpus_version_id<>$1
    AND NOT EXISTS(SELECT 1 FROM public.text_chunks t WHERE t.index_version_id=c.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM gc_source_metadata_indices s WHERE s.index_id=c.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM graph_metadata.versions g WHERE g.corpus_version_id=c.corpus_version_id)
    AND NOT EXISTS(SELECT 1 FROM graph_metadata.wbs03_envelopes g WHERE g.corpus_version_id=c.corpus_version_id)''',cid)
  await conn.execute('''DELETE FROM public.index_versions i WHERE i.index_version_id<>$1
    AND NOT EXISTS(SELECT 1 FROM public.text_chunks t WHERE t.index_version_id=i.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM gc_source_metadata_indices s WHERE s.index_id=i.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM public.corpus_versions c WHERE c.index_version_id=i.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM graph_metadata.versions g WHERE g.index_version_id=i.index_version_id)
    AND NOT EXISTS(SELECT 1 FROM graph_metadata.wbs03_envelopes g WHERE g.index_version_id=i.index_version_id)''',target)
  missing=await conn.fetchval('''SELECT count(*) FROM gc_kept k JOIN public.documents d USING(document_id)
    WHERE d.doc_type<>'NEWS' AND NOT EXISTS(SELECT 1 FROM public.text_chunks t
      WHERE t.index_version_id=$1 AND t.document_id=k.document_id AND t.chunk_index=k.chunk_index
       AND t.content_hash=k.content_hash)''',target)
  missing_docs=await conn.fetchval('''SELECT count(*) FROM public.documents d WHERE d.doc_type<>'NEWS'
    AND NOT EXISTS(SELECT 1 FROM public.corpus_documents cd WHERE cd.corpus_version_id=$1 AND cd.document_id=d.document_id)''',cid)
  after=dict(await conn.fetchrow('''SELECT
    (SELECT count(*) FROM public.documents WHERE doc_type<>'NEWS') documents,
    (SELECT count(*) FROM public.observations) observations,
    (SELECT count(*) FROM public.price_bars) prices,
    (SELECT count(*) FROM research_chat.messages) messages'''))
  if before!=after or missing or missing_docs:raise ValueError('NON_NEWS_PRESERVATION_CHECK_FAILED')
  remaining=await conn.fetchval('SELECT count(*) FROM public.text_chunks WHERE index_version_id<>$1',target)
  return dict(applied=True,corpus_id=str(cid),index_id=str(target),chunks=count,
    catalog_documents=catalog_count,protected_counts=after,
    expired_news=expired,old_vectors_removed=removed,retained_source_anchors=remaining,
    missing_non_news_documents=missing_docs,missing_non_news_chunks=missing)


async def main():
 from src.core.config import get_settings
 from src.documents.admin_news_index import connect_writer
 from src.documents.admin_ingestion import Queue
 settings=get_settings();q=Queue(settings.admin_ingestion_directory);conn=await connect_writer(settings)
 try:
  with q.connect() as control:
   if control.execute("SELECT 1 FROM jobs WHERE status IN('QUEUED','RUNNING')").fetchone():
    raise ValueError('ANOTHER_NEWS_JOB_IS_RUNNING')
   result=await consolidate(conn,settings,'--apply' in sys.argv)
   if result.get('applied'):
    control.execute('UPDATE serving_corpus SET corpus_id=?,index_id=? WHERE id=1',(result['corpus_id'],result['index_id']))
    control.execute("UPDATE jobs SET status='ARCHIVED' WHERE kind IN('INDEX','SHARED') AND status IN('ACTIVE','INDEXED')")
    cutoff=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat()
    control.execute('''UPDATE articles SET status='DELETED',payload=?
      WHERE created_at<? AND status<>'DELETED' ''',
      (json.dumps(dict(deleted=True,reason='NEWS_RETENTION_7D')),cutoff))
   progress('completed',**result)
 finally:await conn.close()

if __name__=='__main__':asyncio.run(main())
