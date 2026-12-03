"""Administrator-only account and user-to-chat/trace links."""
from datetime import datetime
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from ...auth.authorization import require_roles
from ...auth import application
from ...core.db import get_pool

access = require_roles('ADMINISTRATOR')
router = APIRouter(prefix='/api/v1/admin/users',tags=['admin-users'],dependencies=[Depends(access)])


class AccessUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    is_active: bool = Field(strict=True)
    roles: list[str] = Field(min_length=1,max_length=20)
    expected_updated_at: datetime
    reason: str = Field(min_length=3,max_length=1000)

    @field_validator('expected_updated_at')
    @classmethod
    def timezone_required(cls,value):
        if value.tzinfo is None:raise ValueError('Timezone required')
        return value

    @field_validator('reason')
    @classmethod
    def reason_required(cls,value):
        if len(value.strip())<3:raise ValueError('Reason required')
        return value.strip()


async def _execute(operation, *args, **kwargs):
    try:
        return await operation(*args, **kwargs)
    except application.AuthFailure as exc:
        raise HTTPException(exc.status_code, detail=exc.detail, headers=exc.headers) from None


@router.get('')
async def users(search: str=Query('',max_length=100),offset: int=Query(0,ge=0),limit: int=Query(20,ge=1,le=100)):
    return await _execute(application.list_managed_accounts, get_pool(), search=search, offset=offset, limit=limit)


@router.get('/{user_id}')
async def user(user_id: UUID):
    return await _execute(application.get_managed_account, get_pool(), user_id)


@router.put('/{user_id}/access')
async def change_access(user_id: UUID,payload: AccessUpdate,principal=Depends(access)):
    return await _execute(
        application.change_managed_account_access,
        get_pool(), user_id, principal.user_id, **payload.model_dump(),
    )


@router.get('/{user_id}/conversations')
async def user_conversations(user_id: UUID,offset: int=Query(0,ge=0),limit: int=Query(20,ge=1,le=100)):
    return await _execute(application.list_managed_account_conversations, get_pool(), user_id, offset=offset, limit=limit)
