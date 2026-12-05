"""Watchlist operations scoped to the authenticated user."""
from . import repository


async def list_for_user(pool, user_id):
    async with pool.acquire() as conn:
        items, companies = await repository.list_for_user(conn, user_id)
    return {"items": [dict(row) for row in items], "companies": [dict(row) for row in companies]}


async def follow(pool, user_id, symbol):
    async with pool.acquire() as conn:
        # Business Rule
        company_id = await repository.find_active_company(conn, symbol.upper())
        if company_id is None:
            return False
        await repository.add(conn, user_id, company_id)
    return True


async def unfollow(pool, user_id, symbol):
    async with pool.acquire() as conn:
        await repository.remove(conn, user_id, symbol.upper())
