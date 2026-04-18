# Flutter Integration Guide: Profile Avatar Upload

> Base URL: https://your-api.com/api  
> Auth: Bearer access token required for all endpoints in this flow

---

## Overview

This guide explains how frontend should implement profile avatar upload using the existing decoupled media pipeline:

1. Request presigned upload URL from backend
2. Upload image bytes directly to Cloudflare R2
3. Confirm upload status in backend (READY)
4. Bind confirmed media asset as current user avatar
5. Refresh profile state from GET /auth/me

This approach keeps heavy file traffic away from FastAPI and only stores metadata in your database.

---

## API Flow (Required Order)

### Step 1: Request upload URL

Endpoint: POST /media/presigned-url

Request body example:

{
  "filename": "avatar.jpg",
  "content_type": "image/jpeg",
  "file_size_bytes": 482193
}

Response example:

{
  "asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
  "upload_url": "https://<r2-signed-url>",
  "public_url": "https://<cdn>/users/.../avatar.jpg",
  "expires_in": 300
}

Validation notes:
- Backend currently accepts only image/*
- Max file size is 25 MB
- URL expires quickly (default 5 minutes)

### Step 2: Upload image directly to upload_url

Perform HTTP PUT to upload_url with raw file bytes (not JSON, not multipart).

Required headers:
- Content-Type must match exactly what was sent in Step 1 (example: image/jpeg)

Expected result:
- HTTP 200 or 204 from R2-compatible storage

If this step fails:
- Do not call confirm endpoint
- Ask user to retry from Step 1 (new signed URL)

### Step 3: Confirm uploaded media in backend

Endpoint: PATCH /media/{asset_id}/confirm

No request body required.

Response includes media asset with status READY.

Important:
- Only uploader can confirm the asset
- Avatar binding requires READY status

### Step 4: Set profile avatar

Endpoint: PATCH /auth/me/avatar

Request body example:

{
  "media_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1"
}

Success response:
- Returns full MeResponse
- Includes avatar_url and avatar_media_asset_id

### Step 5: Update local user cache

Use response from Step 4 (or call GET /auth/me) to refresh app state:
- avatar_url
- avatar_media_asset_id

---

## End-to-End Sequence

Frontend -> Backend: POST /media/presigned-url  
Backend -> Frontend: asset_id + upload_url + public_url  
Frontend -> R2: PUT binary to upload_url  
R2 -> Frontend: upload success  
Frontend -> Backend: PATCH /media/{asset_id}/confirm  
Backend -> Frontend: media status READY  
Frontend -> Backend: PATCH /auth/me/avatar (media_asset_id)  
Backend -> Frontend: MeResponse with new avatar_url

---

## Flutter Implementation Blueprint (Dio)

## 1) Pick and validate image locally

Client-side checks recommended before API calls:
- Accept only jpg, jpeg, png, webp
- Enforce file size limit (recommended <= 10 MB UX limit)
- Optionally compress large images before upload

## 2) Service contract

Create a dedicated service method:

Future<String> uploadProfileAvatar(File file)

Behavior:
- returns final avatar_url on success
- throws typed exception for each failure stage

## 3) Suggested pseudo flow

A. Call POST /media/presigned-url  
B. PUT bytes to upload_url (no auth header required for signed URL)  
C. Call PATCH /media/{asset_id}/confirm  
D. Call PATCH /auth/me/avatar with media_asset_id  
E. Save returned MeResponse to auth/user store

---

## Request/Response Contracts

### A) POST /media/presigned-url

Headers:
- Authorization: Bearer <access_token>
- Content-Type: application/json

Body fields:
- filename: string
- content_type: string (image/jpeg, image/png, image/webp)
- file_size_bytes: int
- organization_id: optional int (do not send for profile avatar)
- activity_id: optional int (do not send for profile avatar)

### B) PUT <upload_url>

Headers:
- Content-Type: same MIME type as Step A

Body:
- raw bytes of file

### C) PATCH /media/{asset_id}/confirm

Headers:
- Authorization: Bearer <access_token>

### D) PATCH /auth/me/avatar

Headers:
- Authorization: Bearer <access_token>
- Content-Type: application/json

Body:

{
  "media_asset_id": "uuid"
}

---

## UI/UX Recommendations

### Upload states

Use explicit state machine in UI:
- idle
- preparing
- requesting_url
- uploading
- confirming
- applying_avatar
- success
- failed

This gives clear progress feedback and better retry control.

### Retry policy

- If Step 1 fails: retry request URL
- If Step 2 fails: restart from Step 1 (URL may expire)
- If Step 3 fails: allow retry confirm
- If Step 4 fails: allow retry set avatar using same media_asset_id

### Optimistic preview

- Show local image preview immediately after file pick
- Only persist profile state after Step 4 success
- On failure, keep previous avatar_url in profile store

---

## Error Handling Matrix

### POST /media/presigned-url
- 400: invalid file type or oversized file
- 401: token invalid/expired
- 503: upload service unavailable

### PUT upload_url
- 403: signed URL expired or invalid signature
- 400: content-type mismatch
- 5xx: object storage transient failure

### PATCH /media/{asset_id}/confirm
- 401: auth issue
- 403: trying to confirm someone else's asset
- 404: asset not found

### PATCH /auth/me/avatar
- 400: asset not READY or not personal upload
- 403: asset belongs to another user
- 404: asset does not exist

Frontend mapping suggestion:
- 400 -> show actionable input message
- 401 -> trigger token refresh/login
- 403 -> show permission message
- 404 -> ask user to re-upload
- 5xx -> generic retry toast

---

## Security and Consistency Notes

- Do not expose upload_url in logs; treat as temporary secret.
- Do not pass organization_id or activity_id for personal avatar uploads.
- Always use the same MIME type for Step 1 and Step 2.
- Never mark avatar locally as final before Step 4 succeeds.

---

## Minimal QA Checklist

1. Upload jpg avatar under 1 MB -> success end-to-end
2. Upload unsupported file type -> Step 1 rejected
3. Expired signed URL -> Step 2 fails and restart works
4. Confirm works but set avatar fails -> retry Step 4 works
5. Refresh app -> avatar persists from GET /auth/me
6. Another user cannot set your media asset as avatar

---

## Integration with Existing Profile Screen

On profile screen load:
- Read avatar_url from GET /auth/me response
- If null, show placeholder avatar

On avatar edit action:
- Run full flow above
- Update in-memory user model + persisted cache
- Rebuild profile header widget

---

## Suggested Dart Models

PresignedUrlResponse:
- assetId
- uploadUrl
- publicUrl
- expiresIn

UpdateMyAvatarRequest:
- mediaAssetId

MeResponse additions:
- avatarUrl
- avatarMediaAssetId

Keep serializer field names aligned with backend JSON keys.
