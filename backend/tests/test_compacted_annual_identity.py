import hashlib
import uuid
from unittest.mock import AsyncMock
from types import SimpleNamespace
import json

import pytest

from src.documents.annual_source_reader import _annual_binding
from src.documents.chunk_reconstruction import ReconstructionError
from src.documents.release_identity import release_document_id


@pytest.mark.asyncio
async def test_compact_annual_identity_replays_without_retaining_parent_vectors(monkeypatch):
    origin=str(uuid.uuid4());current=str(uuid.uuid4());corpus=str(uuid.uuid4());source=str(uuid.uuid4())
    document=release_document_id(origin,source);digest='a'*64
    locator={'reconstruction':{'document_id':source,'chunk_index':0}}
    chunk=str(uuid.UUID(hashlib.md5(f'compact:{current}:{document}:0:{digest}'.encode()).hexdigest()))
    row=dict(document_id=document,index_version_id=current,chunk_id=chunk,chunk_index=0,content_hash=digest)
    root=dict(index_version_id=current,corpus_version_id=corpus,source_index_version_id=origin,
              compaction={'schema_version':'finmind-corpus-compaction-v1','identity':'document-position-content-sha256'})
    read=AsyncMock(return_value=root)
    monkeypatch.setattr('src.documents.shared_source.read_release_root',read)
    conn=AsyncMock()
    binding=await _annual_binding(conn,row,locator,corpus,{})
    assert binding['mode']=='COMPACTED_RELEASE_SOURCE_ALIAS_V1'
    assert binding['source_document_id']==source
    conn.fetch.assert_not_awaited()
    with pytest.raises(ReconstructionError,match='compact chunk identity'):
        await _annual_binding(conn,dict(row,chunk_id=str(uuid.uuid4())),locator,corpus,{})
    with pytest.raises(ReconstructionError):
        await _annual_binding(conn,dict(row,content_hash='b'*64),locator,corpus,{})


@pytest.mark.asyncio
async def test_daily_shared_copy_does_not_inherit_compact_chunk_identity(monkeypatch):
    from src.documents.admin_shared_index import merge_shared
    base=str(uuid.uuid4());target=str(uuid.uuid4());cid=str(uuid.uuid4());newcid=str(uuid.uuid4())
    conn=AsyncMock()
    conn.fetchrow.return_value=dict(index_version_id=uuid.UUID(base),chunker_version='shared-source-v1',
        embedding_model='model@revision',corpus_status='FROZEN',index_status='ACTIVE')
    root=dict(schema_version='finmind-shared-source-release-v1',index_version_id=base,
        corpus_version_id=cid,sources=[],source_index_version_id=base,
        compaction={'schema_version':'finmind-corpus-compaction-v1'})
    monkeypatch.setattr('src.documents.shared_source.read_release_root',AsyncMock(return_value=root))
    manifest={'corpus_version_id':newcid,'manifest_sha256':'a'*64}
    monkeypatch.setattr('src.documents.corpus_manifest.read_manifest',AsyncMock(return_value=manifest))
    monkeypatch.setattr('src.documents.corpus_manifest.register_manifest',AsyncMock())
    await merge_shared(conn,target,cid,SimpleNamespace(embedding_model_ref='model@revision'))
    stored=json.loads(conn.execute.await_args_list[-1].args[-1])
    assert stored['index_version_id']==target
    assert 'compaction' not in stored
