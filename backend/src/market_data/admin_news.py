"""Public source metadata from completed admin ingestion, never review drafts."""
import json
from datetime import datetime
from urllib.parse import urlsplit

from .session import VN


def published_admin_news(root, limit, symbol=None):
    from ..documents.admin_ingestion import Queue
    queue=Queue(root)
    # SQLite's datetime() is unavailable on PostgreSQL. Invalid source dates
    # remain last instead of failing the entire user-facing news feed.
    published_order = ("CASE WHEN pg_input_is_valid(payload->>'published_at', 'timestamptz') "
                       "THEN (payload->>'published_at')::timestamptz END DESC NULLS LAST"
                       if queue.postgres else "datetime(json_extract(payload,'$.published_at')) DESC")
    company_filter = ("" if symbol is None
                      else "AND jsonb_exists(payload->'symbols',?)" if queue.postgres
                      else "AND EXISTS(SELECT 1 FROM json_each(payload,'$.symbols') WHERE value=?)")
    with queue.connect() as conn:
        rows=conn.execute(f'''SELECT id,payload FROM articles WHERE status='INDEXED' {company_filter}
            ORDER BY {published_order},created_at DESC,id LIMIT ?''',
            (*(() if symbol is None else (symbol,)),limit*3)).fetchall()
    articles=[];seen=set()
    for row in rows:
        payload=json.loads(row['payload']);url=payload.get('url') or ''
        try:parsed=urlsplit(url)
        except ValueError:continue
        src = str(payload.get('source') or '').strip().lower()
        host = (parsed.hostname or '').lower()
        valid_host = (
            (src == 'fireant' and host in ('fireant.vn', 'www.fireant.vn'))
            or (src == 'cafef' and host in ('cafef.vn', 'www.cafef.vn'))
        )
        if (not valid_host or parsed.scheme!='https'
                or parsed.username or parsed.password or not payload.get('title') or url in seen):continue
        seen.add(url)
        articles.append({'id':row['id'],'title':payload['title'],'url':url,
            'published_at':payload.get('published_at'),'source':src,
            'description':payload.get('description') or (payload.get('content') or '')[:240],
            'origin':'admin_indexed'})
        if len(articles)>=limit:break
    return articles


def merge_by_date(saved, indexed):
    """Newest first; the same FireAnt post (numeric URL tail) appears once."""
    def key(article):
        tail = urlsplit(article.get('url') or '').path.rstrip('/').split('/')[-1]
        return tail if tail.isdigit() else article.get('url') or article['id']
    def published(article):
        try:
            value = datetime.fromisoformat(article['published_at'])
        except (ValueError, TypeError, KeyError):
            return 0
        return (value if value.tzinfo else value.replace(tzinfo=VN)).timestamp()
    merged = {key(a): a for a in [*indexed, *saved]}
    return sorted(merged.values(), key=published, reverse=True)
