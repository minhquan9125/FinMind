from fastapi import APIRouter, BackgroundTasks, HTTPException, Response, status

from ...auth import application
from ...auth.email_service import send_reset_email
from ...auth.schemas import (
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
)
from ...core.config import get_settings
from ...core.db import get_pool

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


async def _execute(use_case, *args):
    try:
        return await use_case(*args)
    except application.AuthFailure as exc:
        raise HTTPException(exc.status_code, exc.detail, exc.headers) from None


@router.post("/refresh")
async def refresh(payload: RefreshRequest):
    return await _execute(application.refresh, payload, get_pool, get_settings())


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: LogoutRequest):
    await _execute(application.logout, payload, get_pool)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest):
    return await _execute(application.register, payload, get_pool)


@router.post("/login")
async def login(payload: LoginRequest):
    return await _execute(application.login, payload, get_pool, get_settings())


@router.post("/google")
async def login_with_google(payload: GoogleLoginRequest):
    return await _execute(application.login_with_google, payload, get_pool, get_settings())


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(payload: ForgotPasswordRequest, background_tasks: BackgroundTasks):
    result, notification = await _execute(application.forgot_password, payload, get_pool, get_settings)
    if notification is not None:
        background_tasks.add_task(send_reset_email, *notification)
    return result


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(payload: ResetPasswordRequest):
    await _execute(application.reset_password, payload, get_pool, get_settings)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
