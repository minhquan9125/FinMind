"""Server-side authentication and role checks for protected API routes."""

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .application import AuthFailure, resolve_principal
from .principal import Principal
from ..core.config import get_settings
from ..core.db import get_pool


bearer = HTTPBearer(auto_error=False)


async def current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> Principal:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required",headers={'WWW-Authenticate':'Bearer'})
    try:
        return await resolve_principal(credentials.credentials, get_pool, get_settings)
    except AuthFailure as exc:
        raise HTTPException(exc.status_code, exc.detail, exc.headers) from None


def require_roles(*allowed: str):
    async def check(principal: Principal = Depends(current_principal)) -> Principal:
        if not principal.roles.intersection(allowed):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return principal

    return check


READ_ROLES = ("RESEARCHER", "FINANCIAL_ANALYST", "DATA_ENGINEER", "EVALUATOR", "ADMINISTRATOR")
WRITE_ROLES = ("DATA_ENGINEER", "ADMINISTRATOR")
