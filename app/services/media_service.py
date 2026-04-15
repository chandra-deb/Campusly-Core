from datetime import datetime, timezone
import uuid
import boto3
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException
from botocore.config import Config
from botocore.exceptions import ClientError
import logging

from app.core.config import settings
from app.models.media_asset import MediaAsset
from app.models.enums import MediaStatus
from app.exceptions import NotFoundError, AuthorizationError

logger = logging.getLogger(__name__)

class MediaService:
    def __init__(self):
        # Configure boto3 client for Cloudflare R2
        # If R2 specific config is missing, default S3 config could be supported or raise warning
        self.r2_endpoint = f"https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com" if settings.R2_ACCOUNT_ID else None
        
        if self.r2_endpoint and settings.R2_ACCESS_KEY and settings.R2_SECRET_KEY:
            self.s3_client = boto3.client(
                "s3",
                endpoint_url=self.r2_endpoint,
                aws_access_key_id=settings.R2_ACCESS_KEY,
                aws_secret_access_key=settings.R2_SECRET_KEY,
                region_name="auto", 
                config=Config(signature_version="s3v4"),
            )
            self.enabled = True
        else:
            logger.warning("R2/S3 Credentials are not fully set. Media uploads will fail.")
            self.s3_client = None
            self.enabled = False

    def _generate_bucket_path(
        self, 
        asset_id: uuid.UUID, 
        original_filename: str, 
        user_id: str, 
        organization_id: int | None = None, 
        activity_id: int | None = None
    ) -> str:
        """
        Organize folders cleanly inside the R2 bucket for manual browsing:
        
        1. If it's for an activity (by an org):
           `organizations/{org_id}/activities/{activity_id}/{asset_id}_{filename}`
           
        2. If it's a personal user upload:
           `users/{user_id}/{year}/{month}/{asset_id}_{filename}`
        """
        # Clean the filename quickly to remove odd characters
        clean_name = "".join([c for c in original_filename if c.isalnum() or c in ".-_"]).rstrip()
        
        now = datetime.now(timezone.utc)
        
        if organization_id and activity_id:
            return f"organizations/{organization_id}/activities/{activity_id}/{asset_id}_{clean_name}"
        
        if organization_id:
            return f"organizations/{organization_id}/general/{now.year}/{now.month:02d}/{asset_id}_{clean_name}"
            
        return f"users/{user_id}/{now.year}/{now.month:02d}/{asset_id}_{clean_name}"

    async def generate_presigned_upload_url(
        self,
        session: AsyncSession,
        user_id: str,
        filename: str,
        content_type: str,
        file_size_bytes: int,
        organization_id: int | None = None,
        activity_id: int | None = None,
    ) -> dict:
        """
        Generates a secure S3/R2 presigned URL and tracks the pending upload in the database.
        """
        if not self.enabled:
            raise HTTPException(status_code=503, detail="Media uploads are currently disabled on this server.")

        # Create UUID for the asset
        asset_id = uuid.uuid4()
        
        # Determine R2 Object Key (path)
        bucket_path = self._generate_bucket_path(
            asset_id=asset_id,
            original_filename=filename,
            user_id=user_id,
            organization_id=organization_id,
            activity_id=activity_id,
        )
        
        # Public URL
        public_url = f"{settings.R2_PUBLIC_URL_PREFIX}/{bucket_path}"

        # 1. Ask Boto3 for Pre-signed URL
        try:
            presigned_url = self.s3_client.generate_presigned_url(
                ClientMethod="put_object",
                Params={
                    "Bucket": settings.R2_BUCKET_NAME,
                    "Key": bucket_path,
                    "ContentType": content_type,
                    "ContentLength": file_size_bytes, # Prevent uploading oversized payload
                },
                ExpiresIn=300 # 5 minutes
            )
        except ClientError as e:
            logger.error(f"Failed to generate presigned upload URL: {e}")
            raise HTTPException(status_code=500, detail="Failed to generate upload link")

        # 2. Save Pending Asset to DB
        media_asset = MediaAsset(
            id=asset_id,
            original_filename=filename,
            file_size_bytes=file_size_bytes,
            content_type=content_type,
            bucket_path=bucket_path,
            public_url=public_url,
            status=MediaStatus.PENDING,
            uploaded_by_user_id=user_id,
            organization_id=organization_id,
            activity_id=activity_id,
        )
        
        session.add(media_asset)
        await session.commit()
        await session.refresh(media_asset)
        
        return {
            "asset_id": str(asset_id),
            "upload_url": presigned_url,
            "public_url": public_url,
            "expires_in": 300
        }

    async def confirm_upload(
        self,
        session: AsyncSession,
        asset_id: uuid.UUID,
        user_id: str,
    ) -> MediaAsset:
        """
        Confirms an upload was successful and changes state to READY.
        """
        asset = await session.get(MediaAsset, asset_id)
        if not asset:
            raise NotFoundError("Media asset not found")
            
        if asset.uploaded_by_user_id != user_id:
            raise AuthorizationError("You do not have permission to modify this asset")
            
        asset.status = MediaStatus.READY
        session.add(asset)
        await session.commit()
        await session.refresh(asset)
        
        return asset

# Export a configured instance
media_service = MediaService()