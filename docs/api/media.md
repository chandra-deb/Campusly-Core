# Media API

## Overview
The Media API provides a decoupled upload flow for post images using Cloudflare R2 (S3-compatible storage).

- Frontend uploads files directly to R2 using a short-lived presigned URL.
- Backend stores media ownership and context in the `media_assets` table.
- Uploaded media can be tied to users, organizations, and activities.
- The resulting asset can later be reused by other features, including custom stamp-rule images.

## Endpoints

### POST /media/presigned-url
**Summary:** Generate a one-time upload URL and create a pending media record.

**Auth:** Required (`student` or `admin` token accepted by `get_current_user`)

**Request Body:**

| Field | Type | Required | Description |
|------|------|----------|-------------|
| filename | string | Yes | Original filename, max 255 chars |
| content_type | string | Yes | MIME type, currently must start with `image/` |
| file_size_bytes | integer | Yes | File size in bytes, max 25 MB |
| organization_id | integer | No | Org context for official uploads |
| activity_id | integer | No | Activity context for recap/gallery uploads |

**Response:** `201 Created`

```json
{
  "asset_id": "fbb7f3d0-f0f8-4497-a7b2-509de43f47f0",
  "upload_url": "https://<account>.r2.cloudflarestorage.com/...",
  "public_url": "https://media.cams.edu/organizations/3/activities/42/fbb7f3d0-..._cover.jpg",
  "expires_in": 300
}
```

**Validation Rules:**
- Only images are accepted (`content_type` must start with `image/`).
- Maximum file size is 25 MB.
- URL expires in 300 seconds.

**Errors:**
- `400` — Unsupported content type or oversized file
- `401` — Authentication required
- `503` — Storage credentials/config are not enabled on the server

### PATCH /media/{asset_id}/confirm
**Summary:** Confirm successful upload and mark media as ready.

**Auth:** Required (must be uploader of the media asset)

**Path Parameters:**

| Field | Type | Required | Description |
|------|------|----------|-------------|
| asset_id | UUID | Yes | Media asset identifier |

**Response:** `200 OK`

```json
{
  "id": "fbb7f3d0-f0f8-4497-a7b2-509de43f47f0",
  "original_filename": "cover.jpg",
  "content_type": "image/jpeg",
  "file_size_bytes": 845001,
  "public_url": "https://media.cams.edu/organizations/3/activities/42/fbb7f3d0-..._cover.jpg",
  "status": "READY",
  "uploaded_by_user_id": "u_123",
  "organization_id": 3,
  "activity_id": 42,
  "created_at": "2026-04-15T14:45:10.000000+00:00"
}
```

**Errors:**
- `401` — Authentication required
- `403` — Current user is not the uploader
- `404` — Media asset not found

## Upload Flow
1. Frontend calls `POST /media/presigned-url` with file metadata.
2. Backend creates `media_assets` row with `PENDING` status and returns `upload_url`.
3. Frontend uploads file bytes directly to R2 using `PUT upload_url`.
4. Frontend calls `PATCH /media/{asset_id}/confirm`.
5. Backend marks media as `READY`, and frontend can embed `public_url` in markdown.

## Reuse in Stamp Rules
Draft activity configuration can reuse this media pipeline:

1. Upload and confirm a media asset through the standard flow.
2. Pass the returned `asset_id` as `stamp_image_asset_id` in the stamp-rule create or update request.
3. The stamp-rule API derives `stamp_image_url` from the linked asset's `public_url`.

Additional stamp-rule validation:
- Asset must already be `READY`
- Asset must be an image MIME type
- Asset must belong to the same organization or exact activity

## Storage Path Convention
R2 object keys are generated for easy manual browsing in bucket explorer:

- Activity recap image:
  `organizations/{organization_id}/activities/{activity_id}/{asset_uuid}_{filename}`
- General organization image:
  `organizations/{organization_id}/general/{yyyy}/{mm}/{asset_uuid}_{filename}`
- Personal user image:
  `users/{user_id}/{yyyy}/{mm}/{asset_uuid}_{filename}`

## Configuration
Required environment-backed settings:

- `R2_ACCOUNT_ID`
- `R2_ACCESS_KEY`
- `R2_SECRET_KEY`
- `R2_BUCKET_NAME`
- `R2_PUBLIC_URL_PREFIX`
