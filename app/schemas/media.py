from typing import Optional
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime
import uuid
from app.models.enums import MediaStatus

class PresignedUrlRequest(BaseModel):
    """Payload to request an upload URL to Cloudflare R2"""
    filename: str = Field(..., max_length=255, description="Original filename of the asset")
    content_type: str = Field(..., max_length=100, description="MIME type, e.g. image/jpeg")
    file_size_bytes: int = Field(..., description="Total size in bytes")
    
    organization_id: Optional[int] = Field(None, description="If this is an official upload")
    activity_id: Optional[int] = Field(None, description="If this is tied to a specific activity recap/gallery")

class PresignedUrlResponse(BaseModel):
    """URL response object returning S3 PUT string and info"""
    asset_id: uuid.UUID
    upload_url: str = Field(..., description="The direct secure Cloudflare R2 string for the PUT request")
    public_url: str = Field(..., description="The CDN url that will be public after completion")
    expires_in: int = Field(300, description="Expiration in seconds")

class MediaAssetResponse(BaseModel):
    """Information returned for confirmed or listed MediaAssets"""
    id: uuid.UUID
    original_filename: str
    content_type: str
    file_size_bytes: int
    public_url: str
    status: MediaStatus
    uploaded_by_user_id: Optional[str]
    organization_id: Optional[int]
    activity_id: Optional[int]
    created_at: datetime
    
    model_config = ConfigDict(from_attributes=True)