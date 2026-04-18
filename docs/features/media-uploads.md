# Media Uploads

## Summary
Media uploads are decoupled from post creation and other image-backed features. The frontend uploads images directly to Cloudflare R2 and then reuses the resulting `MediaAsset` for posts, profiles, and custom stamp-rule images.

## Problem
Uploading images through FastAPI adds unnecessary load and bandwidth pressure.

- Every file would pass through backend workers.
- Burst uploads can degrade API latency.
- We still need strong ownership/audit metadata for each file.

## Solution
Use presigned URL uploads with a tracking table.

- Backend issues short-lived presigned upload URLs.
- Frontend uploads bytes directly to R2.
- Backend tracks upload ownership and context in `media_assets`.
- Frontend confirms upload to transition status from `PENDING` to `READY`.

## User Flow
1. User selects an image in the post editor.
2. Frontend requests `POST /media/presigned-url`.
3. Backend returns `upload_url`, `asset_id`, and `public_url`.
4. Frontend uploads image directly to R2.
5. Frontend calls `PATCH /media/{asset_id}/confirm`.
6. Frontend inserts `public_url` into markdown.
7. User saves/publishes post content.

### Stamp Rule Image Flow
1. President selects a custom stamp image while editing a draft activity.
2. Frontend requests `POST /media/presigned-url` with organization or activity context.
3. Frontend uploads the image directly to R2.
4. Frontend calls `PATCH /media/{asset_id}/confirm` so the asset becomes `READY`.
5. Frontend sends `stamp_image_asset_id` in the stamp-rule create or update request.
6. Activity detail responses expose `stamp_image_url` derived from the linked media asset.

## Technical Details
### Data Model
`media_assets` includes:

- Uploader identity: `uploaded_by_user_id`
- Organization context: `organization_id` (optional)
- Activity context: `activity_id` (optional)
- Lifecycle: `status` (`PENDING`, `READY`, `FAILED`, `ORPHANED`)
- Storage details: `bucket_path`, `public_url`, metadata fields

### Why Activity Context Matters
When images are uploaded with `activity_id`, recap experiences can render activity galleries without parsing post markdown.

Example query pattern:
- all gallery assets for activity: filter by `activity_id` and `status=READY`
- official org recap assets: filter by `organization_id`, `activity_id`, `status=READY`
- draft stamp-rule image: filter by `organization_id` or exact `activity_id`, `status=READY`, and image MIME type

### Folder Strategy in R2
Object keys are structured for easy manual inspection:

- `organizations/{org_id}/activities/{activity_id}/...`
- `organizations/{org_id}/general/{yyyy}/{mm}/...`
- `users/{user_id}/{yyyy}/{mm}/...`

## Security and Validation
- Upload URL expires after 300 seconds.
- Only `image/*` content types are accepted.
- Max file size currently set to 25 MB.
- Only uploader can confirm a media asset.
- If R2 credentials are not configured, API returns `503`.
- Stamp-rule attachment adds downstream validation that the READY image asset must belong to the same organization or exact activity.

## Future Considerations
- Add cleanup worker for stale `PENDING` assets older than a threshold.
- Add moderation/virus scanning pipeline for sensitive environments.
- Add signed-delivery URLs if private media is needed in the future.
- Add endpoint to list assets by activity for recap gallery UI.
