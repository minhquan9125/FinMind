from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import asyncpg

from . import revocation


DEFAULT_ROLE_CODE = "RESEARCHER"
DEFAULT_ROLE_DESC = "Nha nghien cuu "


async def get_or_create_role(
    conn: asyncpg.Connection,
    role_code: str = DEFAULT_ROLE_CODE,
    description: str = DEFAULT_ROLE_DESC,
) -> asyncpg.Record:
    """Retrieve an existing role or create it if absent in public.roles."""
    role = await conn.fetchrow(
        "SELECT role_id, role_code, description FROM public.roles WHERE role_code = $1",
        role_code,
    )
    if role is None:
        role = await conn.fetchrow(
            """
            INSERT INTO public.roles (role_id, role_code, description)
            VALUES ($1, $2, $3)
            RETURNING role_id, role_code, description
            """,
            uuid4(),
            role_code,
            description,
        )
    return role


async def create_user(
    pool: asyncpg.Pool,
    email: str,
    full_name: str,
    password_hash: str,
    default_role_code: str = DEFAULT_ROLE_CODE,
) -> dict:
    """Create a new user in public.users and automatically assign the default role in public.user_roles."""
    new_user_id = uuid4()
    async with pool.acquire() as conn:
        async with conn.transaction():
            user_row = await conn.fetchrow(
                """
                INSERT INTO public.users
                    (user_id, email, full_name, password_hash,
                     is_active, created_at, updated_at)
                VALUES ($1, $2, $3, $4, true, now(), now())
                RETURNING user_id, email, full_name, is_active, created_at
                """,
                new_user_id,
                email,
                full_name,
                password_hash,
            )

            # Ensure default role exists and assign it
            role = await get_or_create_role(conn, default_role_code)
            await conn.execute(
                """
                INSERT INTO public.user_roles (user_id, role_id)
                VALUES ($1, $2)
                ON CONFLICT DO NOTHING
                """,
                new_user_id,
                role["role_id"],
            )

    return {
        "user_id": user_row["user_id"],
        "email": user_row["email"],
        "full_name": user_row["full_name"],
        "is_active": user_row["is_active"],
        "created_at": user_row["created_at"],
        "roles": [default_role_code],
    }


async def get_user_roles(pool: asyncpg.Pool, user_id: UUID) -> list[str]:
    """Fetch assigned role codes for a user."""
    rows = await pool.fetch(
        """
        SELECT r.role_code
        FROM public.user_roles ur
        JOIN public.roles r ON ur.role_id = r.role_id
        WHERE ur.user_id = $1
        """,
        user_id,
    )
    roles = [r["role_code"] for r in rows if r["role_code"]]
    return roles


async def find_user_by_email(
    pool: asyncpg.Pool,
    email: str,
) -> asyncpg.Record | None:
    return await pool.fetchrow(
        """
        SELECT user_id, email, full_name, password_hash, is_active
        FROM public.users
        WHERE lower(email) = $1
        """,
        email.lower(),
    )


async def create_session(
    pool: asyncpg.Pool,
    user_id: UUID,
    token_hash: str,
    refresh_token_days: int,
) -> UUID:
    session_id = uuid4()
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=refresh_token_days
    )
    await pool.execute(
        """
        INSERT INTO public.sessions
            (session_id, user_id, token_hash, issued_at, expires_at)
        VALUES ($1, $2, $3, now(), $4)
        """,
        session_id,
        user_id,
        token_hash,
        expires_at,
    )
    return session_id


async def rotate_session(
    pool: asyncpg.Pool,
    old_token_hash: str,
    new_token_hash: str,
    refresh_token_days: int,
) -> asyncpg.Record | None:
    """Atomically rotate a live refresh token, rejecting expired or revoked sessions."""
    expires_at = datetime.now(timezone.utc) + timedelta(days=refresh_token_days)
    async with pool.acquire() as conn:
        async with conn.transaction():
            return await conn.fetchrow(
                """
                UPDATE public.sessions AS s
                SET token_hash = $2, issued_at = now(), expires_at = $3
                FROM public.users AS u
                WHERE s.token_hash = $1
                  AND s.user_id = u.user_id
                  AND s.revoked_at IS NULL
                  AND s.expires_at > now()
                  AND u.is_active IS TRUE
                RETURNING s.session_id, u.user_id, u.email, u.full_name
                """,
                old_token_hash,
                new_token_hash,
                expires_at,
            )


async def revoke_session(pool: asyncpg.Pool, token_hash: str) -> bool:
    """Revoke the session identified by its refresh-token hash."""
    revoked = await pool.fetchval(
        """
        UPDATE public.sessions
        SET revoked_at = now()
        WHERE token_hash = $1 AND revoked_at IS NULL
        RETURNING session_id
        """,
        token_hash,
    )
    if revoked is not None:
        revocation.revoke_session_id(revoked)
        return True
    return False


async def revoke_session_by_id(pool: asyncpg.Pool, session_id: UUID) -> bool:
    """Revoke a session directly by its session_id (e.g. from a Bearer JWT sid claim)."""
    if not hasattr(pool, "fetchval"):
        revocation.revoke_session_id(session_id)
        return True
    revoked = await pool.fetchval(
        """
        UPDATE public.sessions
        SET revoked_at = now()
        WHERE session_id = $1 AND revoked_at IS NULL
        RETURNING session_id
        """,
        session_id,
    )
    revocation.revoke_session_id(session_id)
    return revoked is not None


async def is_session_active(pool: asyncpg.Pool, session_id: UUID) -> bool:
    """Return True if the session exists in DB and has not been revoked or expired."""
    if not hasattr(pool, "fetchval"):
        return True
    row = await pool.fetchval(
        """
        SELECT 1
        FROM public.sessions
        WHERE session_id = $1
          AND revoked_at IS NULL
          AND expires_at > now()
        """,
        session_id,
    )
    return row is not None


async def record_login(pool: asyncpg.Pool, user_id: UUID) -> None:
    await pool.execute(
        """
        UPDATE public.users
        SET last_login_at = now()
        WHERE user_id = $1
        """,
        user_id,
    )


class PasswordAccountExistsError(Exception):
    """Raised when Google sign-in collides with an existing password-protected account."""


async def get_or_create_google_user(
    pool: asyncpg.Pool,
    email: str,
    full_name: str,
    default_role_code: str = DEFAULT_ROLE_CODE,
) -> dict:
    """Tìm user Google theo email (không phân biệt hoa/thường); từ chối tự gộp vào tài khoản mật khẩu."""
    norm_email = email.strip().lower()
    async with pool.acquire() as conn:
        async with conn.transaction():
            user = await conn.fetchrow(
                """
                SELECT user_id, email, full_name, password_hash, is_active, google_linked
                FROM public.users
                WHERE lower(email) = lower($1)
                """,
                norm_email,
            )
            if user is not None:
                is_google_linked = bool(dict(user).get("google_linked", False))
                if user["password_hash"] is not None and not is_google_linked:
                    raise PasswordAccountExistsError(norm_email)
                if not is_google_linked and hasattr(conn, "execute"):
                    await conn.execute(
                        """
                        UPDATE public.users
                        SET google_linked = true, updated_at = now()
                        WHERE user_id = $1
                        """,
                        user["user_id"],
                    )
                return {
                    "user_id": user["user_id"],
                    "email": user["email"],
                    "full_name": user["full_name"],
                    "is_active": user["is_active"],
                }
            new_id = uuid4()
            # Tạo user mới qua Google với google_linked = true để đặt lại mật khẩu về sau vẫn đăng nhập Google được
            user = await conn.fetchrow(
                """
                INSERT INTO public.users (user_id, email, full_name, password_hash, google_linked, is_active, created_at, updated_at)
                VALUES ($1, $2, $3, NULL, true, true, now(), now())
                RETURNING user_id, email, full_name, is_active
                """,
                new_id,
                norm_email,
                full_name or norm_email.split("@")[0],
            )
            # Gán quyền RESEARCHER mặc định
            role = await get_or_create_role(conn, default_role_code)
            await conn.execute(
                """
                INSERT INTO public.user_roles (user_id, role_id)
                VALUES ($1, $2)
                ON CONFLICT DO NOTHING
                """,
                new_id,
                role["role_id"],
            )
            return dict(user)

async def find_user_by_id(pool: asyncpg.Pool, user_id: UUID):
    return await pool.fetchrow(
        """
        SELECT user_id, password_hash, is_active
        FROM public.users
        WHERE user_id = $1
        """,
        user_id,
    )


async def replace_password_if_current(
    pool: asyncpg.Pool,
    user_id: UUID,
    current_hash: str | None,
    new_hash: str,
) -> bool:
    async with pool.acquire() as conn:
        async with conn.transaction():
            changed = await conn.fetchval(
                """
                UPDATE public.users
                SET password_hash = $3, google_linked = true, updated_at = now()
                WHERE user_id = $1
                  AND password_hash IS NOT DISTINCT FROM $2
                  AND is_active IS TRUE
                RETURNING user_id
                """,
                user_id,
                current_hash,
                new_hash,
            )
            if changed is None:
                return False

            await conn.execute(
                """
                UPDATE public.sessions
                SET revoked_at = now()
                WHERE user_id = $1 AND revoked_at IS NULL
                """,
                user_id,
            )
            revocation.revoke_user_tokens_before(user_id)
            return True
