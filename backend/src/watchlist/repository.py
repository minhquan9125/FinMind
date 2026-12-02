"""SQL queries for company watchlists."""

_COMPANY = "c.symbol AS ticker, c.company_name AS name, c.sector, c.exchange"
_ACTIVE = "c.is_active IS NOT FALSE"


async def list_for_user(conn, user_id):
    items = await conn.fetch(
        f"""SELECT {_COMPANY}, w.pinned_at FROM public.watchlists w
            JOIN public.companies c USING (company_id)
            WHERE w.user_id = $1 ORDER BY w.pinned_at NULLS FIRST, c.symbol""",
        user_id)
    companies = await conn.fetch(f"SELECT {_COMPANY} FROM public.companies c WHERE {_ACTIVE} ORDER BY c.symbol")
    return items, companies


async def find_active_company(conn, symbol):
    return await conn.fetchval(
        f"SELECT c.company_id FROM public.companies c WHERE c.symbol = $1 AND {_ACTIVE}", symbol)


async def add(conn, user_id, company_id):
    await conn.execute(
        """INSERT INTO public.watchlists (user_id, company_id, pinned_at) VALUES ($1, $2, now())
           ON CONFLICT (user_id, company_id) DO NOTHING""",
        user_id, company_id)


async def remove(conn, user_id, symbol):
    await conn.execute(
        """DELETE FROM public.watchlists w USING public.companies c
           WHERE w.company_id = c.company_id AND w.user_id = $1 AND c.symbol = $2""",
        user_id, symbol)
