"""Server-side authentication and role checks for protected API routes."""

from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import repository, revocation
from .service import read_access_token, read_access_token_claims
from ..core.config import get_settings
from ..core.db import get_pool


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    roles: frozenset[str]


bearer = HTTPBearer(auto_error=False)


async def current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> Principal:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required",headers={'WWW-Authenticate':'Bearer'})
    token = credentials.credentials
    if revocation.is_token_revoked(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked",headers={'WWW-Authenticate':'Bearer'})
    settings = get_settings()
    try:
        user_id = read_access_token(token, settings)
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token",headers={'WWW-Authenticate':'Bearer'}) from None
    try:
        claims = read_access_token_claims(token, settings)
    except jwt.InvalidTokenError:
        claims = None
    sid = claims.get("sid") if isinstance(claims, dict) else None
    issued_at = claims.get("iat") if isinstance(claims, dict) else None
    if revocation.is_revoked(token=token, session_id=sid, user_id=user_id, issued_at=issued_at):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked",headers={'WWW-Authenticate':'Bearer'})
    pool = get_pool()
    if sid is not None:
        active = await repository.is_session_active(pool, UUID(str(sid)))
        if not active:
            revocation.revoke_session_id(sid, ttl_seconds=settings.access_token_minutes * 60 + 60)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked",headers={'WWW-Authenticate':'Bearer'})
    user = await repository.find_user_by_id(pool, user_id)
    if user is None or user["is_active"] is not True:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive account",headers={'WWW-Authenticate':'Bearer'})
    # Read current grants from the server, so a revoked role takes effect before JWT expiry.
    roles = frozenset(await repository.get_user_roles(pool, user_id))
    return Principal(user_id, roles)


def require_roles(*allowed: str):
    async def check(principal: Principal = Depends(current_principal)) -> Principal:
        if not principal.roles.intersection(allowed):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return principal

    return check


READ_ROLES = ("RESEARCHER", "FINANCIAL_ANALYST", "DATA_ENGINEER", "EVALUATOR", "ADMINISTRATOR")
WRITE_ROLES = ("DATA_ENGINEER", "ADMINISTRATOR")
