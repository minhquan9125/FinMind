"""Per-user company watchlist, stored in public.watchlists."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from ...auth.authorization import READ_ROLES, Principal, require_roles
from ...core.db import get_pool
from ...watchlist import application, repository

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])
reader = require_roles(*READ_ROLES)
Symbol = Annotated[str, Path(pattern=r"^[A-Za-z0-9]{1,10}$")]

@router.get("")
async def watchlist(principal: Principal = Depends(reader), pool=Depends(get_pool)):
    """The user's followed companies, plus every active company that can be added."""
    return await application.list_for_user(pool, principal.user_id)


@router.put("/{symbol}", status_code=204)
async def follow(symbol: Symbol, principal: Principal = Depends(reader), pool=Depends(get_pool)):
    """Follow a company. Following it again keeps the original pinned time."""
    if not await application.follow(pool, principal.user_id, symbol):
        raise HTTPException(status_code=404, detail="Không tìm thấy doanh nghiệp.")


@router.delete("/{symbol}", status_code=204)
async def unfollow(symbol: Symbol, principal: Principal = Depends(reader), pool=Depends(get_pool)):
    """Stop following a company. Removing one that is not followed is not an error."""
    async with pool.acquire() as conn:
        await repository.remove(conn, principal.user_id, symbol.upper())
