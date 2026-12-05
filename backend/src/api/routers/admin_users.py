"""Administrator-only account and user-to-chat/trace links."""
from datetime import datetime
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from ...auth.authorization import require_roles
from ...auth import admin_users as repository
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


class HandoverAdminRequest(AccessUpdate):
    replacement_user_id: UUID


@router.get('')
async def users(search: str=Query('',max_length=100),role: str=Query('',max_length=40),offset: int=Query(0,ge=0),limit: int=Query(20,ge=1,le=100)):
    kwargs={'search':search,'offset':offset,'limit':limit}
    if role:
        kwargs['role']=role
    return await repository.list_users(get_pool(),**kwargs)


@router.get('/{user_id}')
async def user(user_id: UUID):
    item = await repository.get_user(get_pool(),user_id)
    if item is None:raise HTTPException(404,detail='USER_NOT_FOUND')
    return item


@router.put('/{user_id}/access')
async def change_access(user_id: UUID,payload: AccessUpdate,principal=Depends(access)):
    try:
        return await repository.update_access(get_pool(),user_id,principal.user_id,**payload.model_dump())
    except repository.UserAccessError as exc:
        status=404 if str(exc)=='USER_NOT_FOUND' else 403 if str(exc)=='ACTOR_NOT_ADMINISTRATOR' else 409
        raise HTTPException(status,detail=str(exc)) from None


@router.post('/{user_id}/handover-admin')
async def handover_admin(user_id: UUID,payload: HandoverAdminRequest,principal=Depends(access)):
    try:
        return await repository.handover_admin(get_pool(),user_id,principal.user_id,**payload.model_dump())
    except repository.UserAccessError as exc:
        code=str(exc)
        status=404 if code in {'USER_NOT_FOUND','REPLACEMENT_USER_NOT_FOUND'} else 403 if code=='ACTOR_NOT_ADMINISTRATOR' else 409
        raise HTTPException(status,detail=code) from None


@router.get('/{user_id}/conversations')
async def user_conversations(user_id: UUID,offset: int=Query(0,ge=0),limit: int=Query(20,ge=1,le=100)):
    if await repository.get_user(get_pool(),user_id) is None:raise HTTPException(404,detail='USER_NOT_FOUND')
    return await repository.conversations(get_pool(),user_id,offset=offset,limit=limit)
