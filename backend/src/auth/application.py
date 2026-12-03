"""Use cases for account access and authenticated identity."""

from asyncio import to_thread
from http import HTTPStatus
import hmac
import os
from urllib.parse import quote

import asyncpg
import jwt
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from . import admin_users as account_admin_store
from . import repository
from .rate_limiter import login_limiter
from .schemas import (
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
)
from .service import (
    DUMMY_HASH,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    password_hash_version,
    read_access_token,
    read_password_reset_token,
    verify_password,
)

from .principal import Principal


class AuthFailure(Exception):
    def __init__(self, status_code, detail, headers=None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.headers = headers


async def list_managed_accounts(pool, *, search, offset, limit):
    return await account_admin_store.list_users(pool, search=search, offset=offset, limit=limit)


async def get_managed_account(pool, user_id):
    account = await account_admin_store.get_user(pool, user_id)
    if account is None:
        raise AuthFailure(404, 'USER_NOT_FOUND')
    return account


async def list_managed_account_conversations(pool, user_id, *, offset, limit):
    await get_managed_account(pool, user_id)
    return await account_admin_store.conversations(pool, user_id, offset=offset, limit=limit)


async def change_managed_account_access(pool, user_id, actor, *, is_active, roles, expected_updated_at, reason):
    try:
        return await account_admin_store.update_access(
            pool, user_id, actor, is_active=is_active, roles=roles,
            expected_updated_at=expected_updated_at, reason=reason,
        )
    except account_admin_store.UserAccessError as exc:
        code = str(exc)
        status = {'USER_NOT_FOUND': 404, 'ACTOR_NOT_ADMINISTRATOR': 403}.get(code, 409)
        raise AuthFailure(status, code) from None


async def refresh(payload: RefreshRequest, get_pool, settings):
    new_refresh_token, new_token_hash = create_refresh_token()
    user = await repository.rotate_session(
        get_pool(),
        hash_refresh_token(payload.refresh_token),
        new_token_hash,
        settings.refresh_token_days,
    )
    if user is None:
        raise AuthFailure(
            status_code=HTTPStatus.UNAUTHORIZED,
            detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
        )

    roles = await repository.get_user_roles(get_pool(), user["user_id"])
    return {
        "success": True,
        "data": {
            "access_token": create_access_token(user["user_id"], settings, roles),
            "refresh_token": new_refresh_token,
            "token_type": "Bearer",
            "expires_in": settings.access_token_minutes * 60,
            "user": {
                "user_id": str(user["user_id"]),
                "email": user["email"],
                "full_name": user["full_name"],
                "roles": roles,
            },
        },
    }


async def logout(payload: LogoutRequest, get_pool):
    await repository.revoke_session(get_pool(), hash_refresh_token(payload.refresh_token))


async def register(payload: RegisterRequest, get_pool):
    # Hashing is CPU intensive and must run outside the event loop.
    stored_hash = await to_thread(hash_password, payload.password)

    try:
        user = await repository.create_user(
            pool=get_pool(),
            email=payload.email,
            full_name=payload.full_name,
            password_hash=stored_hash,
            default_role_code="RESEARCHER",
        )
    except asyncpg.UniqueViolationError:
        raise AuthFailure(
            status_code=HTTPStatus.CONFLICT,
            detail="Email đã được sử dụng.",
        ) from None

    created_at_str = (
        user["created_at"].isoformat()
        if hasattr(user["created_at"], "isoformat")
        else str(user["created_at"])
    )

    return {
        "success": True,
        "data": {
            "user_id": str(user["user_id"]),
            "email": user["email"],
            "full_name": user["full_name"],
            "roles": user.get("roles", ["RESEARCHER"]),
            "created_at": created_at_str,
        },
    }


async def login(payload: LoginRequest, get_pool, settings):
    # 1. Kiểm tra giới hạn thử liên tiếp (Account Lockout)
    is_locked, remaining_seconds = login_limiter.is_locked(payload.email)
    if is_locked:
        raise AuthFailure(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            detail=f"Tài khoản tạm thời bị khóa do thử sai quá nhiều lần. Vui lòng thử lại sau {remaining_seconds} giây.",
            headers={"Retry-After": str(remaining_seconds)},
        )

    pool = get_pool()
    user = await repository.find_user_by_email(pool, payload.email)

    stored_hash = (
        user["password_hash"]
        if user is not None and user["password_hash"]
        else DUMMY_HASH
    )
    password_is_valid = await to_thread(
        verify_password, payload.password, stored_hash
    )

    # 2. Xử lý khi sai thông tin đăng nhập
    if (
        user is None
        or not password_is_valid
        or user["is_active"] is not True
        or not user["password_hash"]
    ):
        is_now_locked, remaining_or_lockout = login_limiter.record_failure(
            payload.email,
            max_attempts=settings.auth_max_failed_attempts,
            lockout_seconds=settings.auth_lockout_minutes * 60,
        )
        if is_now_locked:
            raise AuthFailure(
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                detail=f"Bạn đã thử đăng nhập sai quá {settings.auth_max_failed_attempts} lần liên tiếp. Tài khoản bị tạm khóa trong {settings.auth_lockout_minutes} phút.",
                headers={"Retry-After": str(remaining_or_lockout)},
            )

        raise AuthFailure(
            status_code=HTTPStatus.UNAUTHORIZED,
            detail="Email hoặc mật khẩu không đúng.",
        )

    # 3. Đăng nhập thành công -> Reset bộ đếm số lần sai
    login_limiter.record_success(payload.email)

    # 4. Lấy danh sách vai trò thực tế của người dùng
    user_roles = await repository.get_user_roles(pool, user["user_id"])

    # 5. Khởi tạo phiên và JWT token
    refresh_token, token_hash = create_refresh_token()
    await repository.create_session(
        pool, user["user_id"], token_hash, settings.refresh_token_days
    )
    await repository.record_login(pool, user["user_id"])

    return {
        "success": True,
        "data": {
            "access_token": create_access_token(
                user["user_id"], settings, user_roles
            ),
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": settings.access_token_minutes * 60,
            "user": {
                "user_id": str(user["user_id"]),
                "email": user["email"],
                "full_name": user["full_name"],
                "roles": user_roles,
            },
        },
    }


async def login_with_google(payload: GoogleLoginRequest, get_pool, settings):
    google_client_id = os.getenv("GOOGLE_CLIENT_ID", "")

    try:
        # google-auth tự động gọi server Google kiểm tra chữ ký điện tử của ID Token
        id_info = id_token.verify_oauth2_token(
            payload.credential,
            google_requests.Request(),
            google_client_id if google_client_id else None,
            clock_skew_in_seconds=5,  # Chấp nhận sai lệch đồng hồ nhỏ giữa Google và backend.
        )
    except Exception as exc:
        raise AuthFailure(
            status_code=HTTPStatus.UNAUTHORIZED,
            detail=f"Token Google không hợp lệ hoặc đã hết hạn: {str(exc)}",
        )

    email = id_info.get("email")
    name = id_info.get("name", "")

    if not email:
        raise AuthFailure(
            status_code=HTTPStatus.BAD_REQUEST,
            detail="Không lấy được địa chỉ email từ tài khoản Google.",
        )

    pool = get_pool()

    user = await repository.get_or_create_google_user(pool, email=email, full_name=name)

    if not user.get("is_active", True):
        raise AuthFailure(
            status_code=HTTPStatus.FORBIDDEN,
            detail="Tài khoản của bạn đã bị khóa.",
        )

    # 3. Lấy quyền và cấp JWT của FinMind
    user_roles = await repository.get_user_roles(pool, user["user_id"])
    refresh_token, token_hash = create_refresh_token()
    await repository.create_session(
        pool, user["user_id"], token_hash, settings.refresh_token_days
    )
    await repository.record_login(pool, user["user_id"])

    return {
        "success": True,
        "data": {
            "access_token": create_access_token(user["user_id"], settings, user_roles),
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": settings.access_token_minutes * 60,
            "user": {
                "user_id": str(user["user_id"]),
                "email": user["email"],
                "full_name": user["full_name"],
                "roles": user_roles,
            },
        },
    }


async def forgot_password(payload: ForgotPasswordRequest, get_pool, get_settings):
    message = "Nếu email đã đăng ký, bạn sẽ nhận được liên kết đặt lại mật khẩu."
    user = await repository.find_user_by_email(get_pool(), payload.email)

    notification = None
    if user and user["is_active"]:
        settings = get_settings()
        token = create_password_reset_token(
            user["user_id"],
            user["password_hash"],
            settings,
        )
        reset_url = (
            f"{settings.frontend_url.rstrip('/')}/reset-password"
            f"#token={quote(token)}"
        )
        notification = (user["email"], reset_url)

    return {"success": True, "message": message}, notification


async def reset_password(payload: ResetPasswordRequest, get_pool, get_settings):
    invalid_message = "Liên kết không hợp lệ hoặc đã hết hạn."

    try:
        user_id, token_password_version = read_password_reset_token(
            payload.recovery_code,
            get_settings(),
        )
    except jwt.InvalidTokenError:
        raise AuthFailure(status_code=400, detail=invalid_message) from None

    pool = get_pool()
    user = await repository.find_user_by_id(pool, user_id)
    if not user or not user["is_active"]:
        raise AuthFailure(status_code=400, detail=invalid_message)

    current_hash = user["password_hash"]
    current_version = password_hash_version(current_hash)
    if not hmac.compare_digest(current_version, token_password_version):
        raise AuthFailure(status_code=400, detail=invalid_message)

    new_hash = await to_thread(hash_password, payload.new_password)
    changed = await repository.replace_password_if_current(
        pool, user_id, current_hash, new_hash
    )
    if not changed:
        raise AuthFailure(status_code=400, detail=invalid_message)


async def resolve_principal(token, get_pool, get_settings) -> Principal:
    try:
        user_id = read_access_token(token, get_settings())
    except jwt.InvalidTokenError:
        raise AuthFailure(status_code=HTTPStatus.UNAUTHORIZED, detail="Invalid access token",headers={'WWW-Authenticate':'Bearer'}) from None
    pool = get_pool()
    user = await repository.find_user_by_id(pool, user_id)
    if user is None or user["is_active"] is not True:
        raise AuthFailure(status_code=HTTPStatus.UNAUTHORIZED, detail="Inactive account",headers={'WWW-Authenticate':'Bearer'})
    # Read current grants from the server, so a revoked role takes effect before JWT expiry.
    roles = frozenset(await repository.get_user_roles(pool, user_id))
    return Principal(user_id, roles)
