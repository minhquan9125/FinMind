import hmac
import inspect
import os
from urllib.parse import quote, urlsplit

import asyncpg
import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from starlette.concurrency import run_in_threadpool

from ...auth import repository, revocation
from ...auth.authorization import bearer
from ...auth.email_service import send_reset_email
from ...auth.rate_limiter import auth_endpoint_limiter, login_limiter, rotated_token_tracker
from ...auth.schemas import (
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    VerifyResetOtpRequest,
)
from ...auth.service import (
    DUMMY_HASH,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    password_hash_version,
    read_access_token_claims,
    read_password_reset_token,
    verify_password,
)
from ...core.config import get_settings
from ...core.db import get_pool

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def _require_endpoint_rate(scope: str, key: str, *, limit: int, window_seconds: int = 900) -> None:
    allowed, retry = auth_endpoint_limiter.allow(
        f"{scope}:{key}", limit=limit, window_seconds=window_seconds
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Bạn thao tác quá nhanh. Vui lòng thử lại sau {retry} giây.",
            headers={"Retry-After": str(retry)},
        )


@router.post("/refresh")
async def refresh(payload: RefreshRequest, request: Request):
    from uuid import uuid4
    _require_endpoint_rate("refresh", _client_ip(request), limit=120, window_seconds=900)
    settings = get_settings()
    pool = get_pool()
    old_hash = hash_refresh_token(payload.refresh_token)
    new_refresh_token, new_token_hash = create_refresh_token()
    user = await repository.rotate_session(
        pool,
        old_hash,
        new_token_hash,
        settings.refresh_token_days,
    )
    if user is None:
        compromised_sid = rotated_token_tracker.pop_compromised_session(old_hash)
        if compromised_sid is not None:
            from uuid import UUID
            ttl = settings.access_token_minutes * 60 + 60
            revocation.revoke_session_id(compromised_sid, ttl_seconds=ttl)
            if hasattr(pool, "execute"):
                await repository.revoke_session_by_id(pool, UUID(str(compromised_sid)))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
        )

    roles = await repository.get_user_roles(pool, user["user_id"])
    session_id = user.get("session_id") if isinstance(user, dict) else (
        user["session_id"] if "session_id" in user.keys() else None
    )
    bound_old = revocation.pop_refresh_session(old_hash)
    effective_sid = session_id if session_id is not None else (bound_old or uuid4())
    rotated_token_tracker.record(old_hash, effective_sid, settings.refresh_token_days * 86400)
    revocation.bind_refresh_session(new_token_hash, effective_sid, ttl_seconds=settings.refresh_token_days * 86400)
    return {
        "success": True,
        "data": {
            "access_token": create_access_token(user["user_id"], settings, roles, session_id=effective_sid),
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


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    payload: LogoutRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    pool = get_pool()
    r_hash = hash_refresh_token(payload.refresh_token)
    await repository.revoke_session(pool, r_hash)
    bound_sid = revocation.pop_refresh_session(r_hash)
    if bound_sid is not None:
        settings = get_settings()
        revocation.revoke_session_id(bound_sid, ttl_seconds=settings.access_token_minutes * 60 + 60)
    if credentials is not None and credentials.credentials:
        settings = get_settings()
        ttl = settings.access_token_minutes * 60 + 60
        sid = None
        try:
            claims = read_access_token_claims(credentials.credentials, settings)
            sid = claims.get("sid")
        except jwt.InvalidTokenError:
            claims = None
        revocation.revoke_token(credentials.credentials, ttl_seconds=ttl, session_id=sid)
        if sid is not None:
            from uuid import UUID
            await repository.revoke_session_by_id(pool, UUID(str(sid)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, request: Request):
    _require_endpoint_rate("register", _client_ip(request), limit=60, window_seconds=900)
    # Argon2 tốn tài nguyên; chạy trong threadpool để không chặn event loop.
    stored_hash = await run_in_threadpool(hash_password, payload.password)

    try:
        user = await repository.create_user(
            pool=get_pool(),
            email=payload.email,
            full_name=payload.full_name,
            password_hash=stored_hash,
            default_role_code="RESEARCHER",
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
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


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    settings = get_settings()
    client_ip = _client_ip(request)

    # 1. Kiểm tra giới hạn thử liên tiếp (Account Lockout & IP Spraying Guard)
    ip_locked, ip_remaining = login_limiter.is_locked(f"ip:{client_ip}")
    if ip_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Quá nhiều lần đăng nhập sai từ địa chỉ mạng này. Vui lòng thử lại sau {ip_remaining} giây.",
            headers={"Retry-After": str(ip_remaining)},
        )
    is_locked, remaining_seconds = login_limiter.is_locked(payload.email)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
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
    password_is_valid = await run_in_threadpool(
        verify_password, payload.password, stored_hash
    )

    # 2. Xử lý khi sai thông tin đăng nhập
    if (
        user is None
        or not password_is_valid
        or user["is_active"] is not True
        or not user["password_hash"]
    ):
        login_limiter.record_failure(
            f"ip:{client_ip}",
            max_attempts=max(100, settings.auth_max_failed_attempts * 20),
            lockout_seconds=settings.auth_lockout_minutes * 60,
        )
        is_now_locked, remaining_or_lockout = login_limiter.record_failure(
            payload.email,
            max_attempts=settings.auth_max_failed_attempts,
            lockout_seconds=settings.auth_lockout_minutes * 60,
        )
        if is_now_locked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Bạn đã thử đăng nhập sai quá {settings.auth_max_failed_attempts} lần liên tiếp. Tài khoản bị tạm khóa trong {settings.auth_lockout_minutes} phút.",
                headers={"Retry-After": str(remaining_or_lockout)},
            )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email hoặc mật khẩu không đúng.",
        )

    # 3. Đăng nhập thành công -> Reset bộ đếm số lần sai
    login_limiter.record_success(payload.email)

    # 4. Lấy danh sách vai trò thực tế của người dùng
    user_roles = await repository.get_user_roles(pool, user["user_id"])

    # 5. Khởi tạo phiên và JWT token
    from uuid import uuid4
    refresh_token, token_hash = create_refresh_token()
    session_id = await repository.create_session(
        pool, user["user_id"], token_hash, settings.refresh_token_days
    )
    effective_sid = session_id if session_id is not None else uuid4()
    revocation.bind_refresh_session(token_hash, effective_sid, ttl_seconds=settings.refresh_token_days * 86400)
    await repository.record_login(pool, user["user_id"])

    return {
        "success": True,
        "data": {
            "access_token": create_access_token(
                user["user_id"], settings, user_roles, session_id=effective_sid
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

@router.post("/google")
async def login_with_google(payload: GoogleLoginRequest, request: Request):
    from uuid import uuid4
    _require_endpoint_rate("google", _client_ip(request), limit=60, window_seconds=900)
    settings = get_settings()
    env_client_id = os.environ.get("GOOGLE_CLIENT_ID")
    google_client_id = (
        env_client_id if env_client_id is not None else getattr(settings, "google_client_id", "")
    ).strip()
    effective_audience = google_client_id or "__UNCONFIGURED_GOOGLE_CLIENT_ID__"

    try:
        # google-auth tự động gọi server Google kiểm tra chữ ký điện tử và audience của ID Token
        id_info = id_token.verify_oauth2_token(
            payload.credential,
            google_requests.Request(),
            effective_audience,
            clock_skew_in_seconds=5,  # Chấp nhận sai lệch đồng hồ nhỏ giữa Google và backend.
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token Google không hợp lệ hoặc đã hết hạn.",
        )

    if not google_client_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Đăng nhập bằng Google chưa được cấu hình trên máy chủ.",
        )

    if id_info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nguồn phát hành token Google không hợp lệ.",
        )

    if id_info.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email của tài khoản Google chưa được xác minh.",
        )

    email = (id_info.get("email") or "").strip().lower()
    name = id_info.get("name", "")

    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Không lấy được địa chỉ email từ tài khoản Google.",
        )

    pool = get_pool()

    try:
        user = await repository.get_or_create_google_user(pool, email=email, full_name=name)
    except repository.PasswordAccountExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tài khoản với email này đã thiết lập mật khẩu. Vui lòng đăng nhập bằng mật khẩu.",
        )

    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản của bạn đã bị khóa.",
        )

    # 3. Lấy quyền và cấp JWT của FinMind
    user_roles = await repository.get_user_roles(pool, user["user_id"])
    refresh_token, token_hash = create_refresh_token()
    session_id = await repository.create_session(
        pool, user["user_id"], token_hash, settings.refresh_token_days
    )
    effective_sid = session_id if session_id is not None else uuid4()
    revocation.bind_refresh_session(token_hash, effective_sid, ttl_seconds=settings.refresh_token_days * 86400)
    await repository.record_login(pool, user["user_id"])

    return {
        "success": True,
        "data": {
            "access_token": create_access_token(user["user_id"], settings, user_roles, session_id=effective_sid),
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

def _resolve_frontend_base_url(request: Request, settings) -> str:
    configured = (settings.frontend_url or settings.frontend_origin or "http://localhost:5173").rstrip("/")
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        parsed = urlsplit(origin)
        if parsed.scheme in ("http", "https") and parsed.netloc and not parsed.username and not parsed.password:
            req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
            req_hostname = urlsplit(f"http://{req_host}").hostname if req_host else None
            allowed_hosts = {
                h
                for h in (
                    req_hostname,
                    urlsplit(settings.frontend_url).hostname,
                    urlsplit(settings.frontend_origin).hostname,
                )
                if h
            }
            if parsed.hostname in allowed_hosts:
                return f"{parsed.scheme}://{parsed.netloc}"
    return configured


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    request: Request,
):
    _require_endpoint_rate("forgot_ip", _client_ip(request), limit=10, window_seconds=900)
    user = await repository.find_user_by_email(get_pool(), payload.email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Email này chưa được đăng ký trong hệ thống.",
        )
    if not user["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản của bạn đã bị khóa.",
        )

    message = "Đã gửi mã xác nhận 6 chữ số và nút đặt lại mật khẩu đến hộp thư của bạn."
    email_allowed, _ = auth_endpoint_limiter.allow(
        f"forgot_email:{payload.email}", limit=3, window_seconds=900
    )
    if not email_allowed:
        return {"success": True, "message": message}

    settings = get_settings()
    token = create_password_reset_token(
        user["user_id"],
        user["password_hash"],
        settings,
    )
    otp_code = revocation.issue_reset_otp(user["email"], ttl_seconds=900)
    base_url = _resolve_frontend_base_url(request, settings)
    reset_url = (
        f"{base_url}/reset-password?email={quote(user['email'])}"
        f"#token={quote(token)}"
    )
    try:
        accepts_otp = len(inspect.signature(send_reset_email).parameters) >= 3
    except (TypeError, ValueError):
        accepts_otp = False
    if accepts_otp:
        background_tasks.add_task(send_reset_email, user["email"], reset_url, otp_code)
    else:
        background_tasks.add_task(send_reset_email, user["email"], reset_url)

    return {"success": True, "message": message}


@router.post("/password/verify-otp")
async def verify_reset_otp(payload: VerifyResetOtpRequest, request: Request):
    _require_endpoint_rate("verify_otp", _client_ip(request), limit=20, window_seconds=900)
    invalid_message = "Mã xác nhận không đúng hoặc đã hết hạn."
    if not revocation.verify_reset_otp(payload.email, payload.otp_code):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=invalid_message)

    user = await repository.find_user_by_email(get_pool(), payload.email)
    if not user or not user["is_active"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=invalid_message)

    token = create_password_reset_token(
        user["user_id"],
        user["password_hash"],
        get_settings(),
    )
    return {"success": True, "data": {"recovery_token": token}}


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(payload: ResetPasswordRequest, request: Request):
    _require_endpoint_rate("reset", _client_ip(request), limit=30, window_seconds=900)
    invalid_message = "Liên kết không hợp lệ hoặc đã hết hạn."

    try:
        user_id, token_password_version = read_password_reset_token(
            payload.recovery_code,
            get_settings(),
        )
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=400, detail=invalid_message) from None

    pool = get_pool()
    user = await repository.find_user_by_id(pool, user_id)
    if not user or not user["is_active"]:
        raise HTTPException(status_code=400, detail=invalid_message)

    current_hash = user["password_hash"]
    current_version = password_hash_version(current_hash)
    if not hmac.compare_digest(current_version, token_password_version):
        raise HTTPException(status_code=400, detail=invalid_message)

    new_hash = await run_in_threadpool(hash_password, payload.new_password)
    changed = await repository.replace_password_if_current(
        pool, user_id, current_hash, new_hash
    )
    if not changed:
        raise HTTPException(status_code=400, detail=invalid_message)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
