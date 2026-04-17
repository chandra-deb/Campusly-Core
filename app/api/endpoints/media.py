from typing import Annotated
import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session
from app.models.user import User
from app.schemas.media import PresignedUrlRequest, PresignedUrlResponse, MediaAssetResponse
from app.services.media_service import media_service

router = APIRouter(prefix="/media", tags=["Media Upload"])

@router.post(
    "/presigned-url",
    response_model=PresignedUrlResponse,
    status_code=201,
    summary="Get a direct Cloudflare R2 Upload URL",
    description="For decoupled frontend uploads. Returns a secure 'PUT' URL to upload the image without passing through the FastAPI server."
)
async def request_upload_url(
    request: PresignedUrlRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Validates user request, sets up the R2 bucket path, and generates a pre-signed S3 compatible URL.
    """
    # Validation constraint logic to ensure safe size
    # Let's say 25MB max file size
    if request.file_size_bytes > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds maximum allowed 25MB.")
        
    if not request.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Only image uploads are currently supported.")

    result = await media_service.generate_presigned_upload_url(
        session=session,
        user_id=current_user.id,
        filename=request.filename,
        content_type=request.content_type,
        file_size_bytes=request.file_size_bytes,
        organization_id=request.organization_id,
        activity_id=request.activity_id,
    )
    
    return PresignedUrlResponse(
        asset_id=uuid.UUID(result["asset_id"]),
        upload_url=result["upload_url"],
        public_url=result["public_url"],
        expires_in=result["expires_in"]
    )

@router.patch(
    "/{asset_id}/confirm",
    response_model=MediaAssetResponse,
    summary="Confirm the R2 Upload was Successful",
    description="Frontend calls this after successfully PUTting the binary to R2. Updates state in DB so it's ready."
)
async def confirm_media_upload(
    asset_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Update internal tracking state to READY
    """
    asset = await media_service.confirm_upload(
        session=session,
        asset_id=asset_id,
        user_id=current_user.id
    )
    
    return asset