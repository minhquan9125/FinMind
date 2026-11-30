import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.documents.admin_news_chat import AdminNewsChat
from src.retrieval_orchestration.stored_news import latest_news
from tests.stored_news_fixture import stored_pack


def entries():
    return [dict(title='FPT hợp tác Nhật Bản công nghệ tăng tốc',
                 url='https://fireant.vn/bai-viet/old/1',published_at='2026-11-20T08:00:00+07:00'),
            dict(title='FPT hợp tác Nhật Bản công nghệ mới',
                 url='https://fireant.vn/bai-viet/new/2',published_at='2026-11-28T08:00:00+07:00'),
            dict(title='FPT trả cổ tức bằng tiền',
                 url='https://fireant.vn/bai-viet/unrelated/3',published_at='2026-11-29T08:00:00+07:00')]


@pytest.mark.parametrize('fallback',[False,True])
def test_admin_topic_prefers_new_relevant_article_and_keeps_old_fallback(fallback):
    service=AdminNewsChat(None,None,SimpleNamespace(admin_ingestion_directory=None))
    refs=[dict(e,symbols=['FPT']) for e in entries()]
    if fallback:refs.pop(1)
    # Also exercise asyncpg's datetime-valued publication field.
    for ref in refs:ref['published_at']=datetime.fromisoformat(ref['published_at'])
    assert service.select('Bài tin FPT hợp tác Nhật Bản công nghệ',refs)[1]==entries()[0 if fallback else 1]['url']
    old=entries()[0]
    assert service.select('Bài tin '+old['title'],refs)[1]==old['url']
    assert service.select('Bài tin FPT tại '+old['url'],refs)[1]==old['url']


@pytest.mark.parametrize('fallback,explicit',[(False,False),(True,False),(False,True)])
def test_serving_news_recency_precedes_semantic_rank_without_replacing_explicit_source(monkeypatch,fallback,explicit):
    data=entries();cid,iid=str(uuid4()),str(uuid4())
    pack=stored_pack(data,{'companies':['FPT']},'FPT hợp tác đối tác Nhật Bản triển khai công nghệ mới trong dự án đã công bố.')
    sources={item['chunk_id']:SimpleNamespace(chunk_id=item['chunk_id'],document_id=item['source_id'],
        index_version_id=iid,active=True,text=item['passage'],locator=item['locator'],
        source_sha256=item['source_sha256'],content_hash=item['content_sha256']) for item in pack['items']}
    rows=[dict(document_id=item['source_id'],chunk_id=item['chunk_id'],title=item['title'],
        source_url=item['source_url'],locator_json=item['locator'],published_at=entry['published_at'])
        for item,entry in zip(pack['items'],data)]
    if fallback:rows.pop(1)
    class Conn:
        @asynccontextmanager
        async def transaction(self,**kwargs):yield
        async def fetch(self,sql,*args):return rows
    class Pool:
        @asynccontextmanager
        async def acquire(self):yield Conn()
    class Retriever:
        pool=Pool();corpus_version_id=cid
        async def _corpus(self):return {'index_version_id':iid}
        async def retrieve(self,*args):
            # The older article has a stronger semantic rank. Recency applies
            # after relevance; the unrelated newest article is never eligible.
            return {**pack,'corpus_version_id':cid,'data_version':{'kind':'INDEX','id':iid},
                    'items':pack['items'][:1 if fallback else 2]}
    class Reader:
        def __init__(self,*args):pass
        async def read_current(self,chunk,*args):return sources[chunk]
    monkeypatch.setattr('src.retrieval_orchestration.stored_news.PostgresSourceReader',Reader)
    query='Bài tin '+data[0]['title'] if explicit else 'Tin FPT hợp tác Nhật Bản công nghệ'
    result=asyncio.run(latest_news(Retriever(),{'companies':['FPT'],'_market_request':{'query':query,'action':'LIST'}}))
    assert result['items'][0]['source_url']==data[0 if fallback or explicit else 1]['url']
    assert all(item['source_url']!=data[2]['url'] for item in result['items'])
