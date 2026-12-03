"""Market and company news source selection and fallback."""
from asyncio import to_thread
import json
import logging

import asyncpg

from .db_news import recent_db_news


class SavedNewsUnavailable(Exception):
    """The saved news reader failed before a fallback could be used."""


async def read_database_news(pool, limit):
    return await recent_db_news(pool, limit)


async def read_market_news(repository, root, db_news, limit):
    try:
        result=await to_thread(repository.get_news, None, limit)
        if not result.get('articles') and root:
            from .admin_news import published_admin_news
            result={**result,'articles':await to_thread(published_admin_news, root, limit)}
    except (OSError, ValueError, TypeError) as exc:
        raise SavedNewsUnavailable() from exc
    if not result.get('articles'):
        # A machine without a local news feed still shows the news already ingested into the database.
        try:
            result={**result,'articles':await db_news(limit)}
        except (RuntimeError, OSError, TimeoutError, asyncpg.PostgresError):
            pass  # no database: keep the honest empty list rather than failing the whole panel
    return result


def read_company_news(repository, root, code, limit):
    try:
        result = repository.get_news(code, limit)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise SavedNewsUnavailable() from exc
    if not root:
        return result
    from .admin_news import merge_by_date, published_admin_news
    try:
        indexed = published_admin_news(root, limit, code)
    except Exception:  # the locally saved news stays available without the admin store
        logging.getLogger('uvicorn.error').warning('company_admin_news_unavailable')
        return result
    return {**result, 'articles': merge_by_date(result.get('articles', []), indexed)[:limit]}
