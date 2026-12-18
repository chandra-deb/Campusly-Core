"""Authenticated FCM device-token registration endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session
from app.models.user import User
from app.schemas.notification import (
    DeviceMessageResponse,
    DeviceRegisterRequest,
    DeviceUnregisterRequest,
)
from app.services.push_device_service import (
    register_push_device,
    unregister_push_device,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.post(
    "/devices",
    response_model=DeviceMessageResponse,
    summary="Register or refresh an FCM device token for the current user",
)
async def register_device(
    payload: DeviceRegisterRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DeviceMessageResponse:
    await register_push_device(
        session,
        user_id=current_user.id,
        token=payload.token,
        platform=payload.platform,
        previous_token=payload.previous_token,
    )
    return DeviceMessageResponse(message="Device registered")


@router.post(
    "/devices/unregister",
    response_model=DeviceMessageResponse,
    summary="Unregister an FCM device token owned by the current user",
)
async def unregister_device(
    payload: DeviceUnregisterRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DeviceMessageResponse:
    await unregister_push_device(
        session,
        user_id=current_user.id,
        token=payload.token,
    )
    return DeviceMessageResponse(message="Device unregistered")
