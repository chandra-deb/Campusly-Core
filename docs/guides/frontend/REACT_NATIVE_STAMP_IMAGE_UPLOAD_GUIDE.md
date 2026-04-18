# React Native Guide: Stamp Image Upload for Draft Activities

> Base URL: `https://your-api.com/api`  
> Auth: Bearer access token required for every backend request in this flow

---

## Overview

This guide explains how the React Native team should implement custom stamp image upload for draft activity stamp rules.

The feature uses the existing media pipeline:

1. Pick image on device
2. Request presigned upload URL from backend
3. Upload raw bytes directly to Cloudflare R2
4. Confirm upload so the media asset becomes `READY`
5. Create or update the stamp rule with `stamp_image_asset_id`
6. Render `stamp_image_url` from activity detail responses

This keeps large file uploads away from FastAPI and reuses the `MediaAsset` model already used elsewhere in the product.

---

## When To Use This Flow

Use this flow when a president/admin configures a stamp rule for an activity in `DRAFT` status and wants a custom image instead of the default generic stamp icon.

Important product rules:
- Stamp image is optional.
- Stamp image can be attached at rule creation time.
- Stamp image can be replaced or cleared only while the parent activity is still `DRAFT`.
- Once the activity is no longer `DRAFT`, the frontend should treat the stamp image as read-only.

---

## End-to-End API Sequence

Frontend -> Backend: `POST /media/presigned-url`  
Backend -> Frontend: `asset_id + upload_url + public_url`  
Frontend -> R2: `PUT` raw bytes to `upload_url`  
R2 -> Frontend: upload success  
Frontend -> Backend: `PATCH /media/{asset_id}/confirm`  
Backend -> Frontend: media asset with `status=READY`  
Frontend -> Backend: `POST /activities/{activity_id}/stamp-rules` or `PATCH /activities/{activity_id}/stamp-rules/{stamp_rule_id}`  
Backend -> Frontend: `StampRuleResponse` with `stamp_image_asset_id` and `stamp_image_url`

---

## Required API Calls

### Step 1: Request upload URL

Endpoint: `POST /media/presigned-url`

Request body example:

```json
{
  "filename": "perfect-attendance.png",
  "content_type": "image/png",
  "file_size_bytes": 248193,
  "organization_id": 12,
  "activity_id": 44
}
```

Notes:
- Send `organization_id` and `activity_id` when the stamp image is being uploaded for a specific activity.
- Backend only accepts `image/*`.
- Max file size is 25 MB.
- Upload URL expires quickly (`expires_in` is currently 300 seconds).

Response example:

```json
{
  "asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
  "upload_url": "https://<signed-r2-url>",
  "public_url": "https://<cdn>/organizations/12/activities/44/7be8f3ab-..._perfect-attendance.png",
  "expires_in": 300
}
```

### Step 2: Upload image bytes directly to `upload_url`

Do an HTTP `PUT` to `upload_url`.

Request requirements:
- No backend auth header needed for the signed URL itself
- Body must be raw file bytes
- `Content-Type` must exactly match the `content_type` sent in Step 1

Expected result:
- R2 usually returns `200` or `204`

If upload fails:
- Do not call confirm
- Restart from Step 1 and request a fresh upload URL

### Step 3: Confirm uploaded asset

Endpoint: `PATCH /media/{asset_id}/confirm`

No request body required.

Response example:

```json
{
  "id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
  "status": "READY",
  "public_url": "https://<cdn>/organizations/12/activities/44/7be8f3ab-...png",
  "organization_id": 12,
  "activity_id": 44
}
```

Important:
- Only the uploader can confirm
- Stamp-rule attachment requires `READY`

### Step 4A: Create a stamp rule with image

Endpoint: `POST /activities/{activity_id}/stamp-rules`

Request body example:

```json
{
  "rule_type": "ALL_SESSIONS",
  "name": "Perfect Attendance",
  "description": "Attend every session to earn this stamp",
  "stamp_image_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1"
}
```

### Step 4B: Update an existing draft stamp rule image

Endpoint: `PATCH /activities/{activity_id}/stamp-rules/{stamp_rule_id}`

Attach or replace image:

```json
{
  "stamp_image_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1"
}
```

Clear image:

```json
{
  "stamp_image_asset_id": null
}
```

Important PATCH behavior:
- If `stamp_image_asset_id` is omitted, keep the existing image
- If `stamp_image_asset_id` is `null`, clear the existing image

---

## Response Fields Frontend Must Support

`StampRuleResponse` now includes:

```json
{
  "id": 9,
  "activity_id": 44,
  "rule_type": "ALL_SESSIONS",
  "name": "Perfect Attendance",
  "description": "Attend every session to earn this stamp",
  "dependent_on_rule_id": null,
  "stamp_image_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
  "stamp_image_url": "https://<cdn>/organizations/12/activities/44/7be8f3ab-...png",
  "display_order": 1,
  "created_at": "2026-04-18T12:00:00Z"
}
```

Also expect `stamp_image_asset_id` and `stamp_image_url` inside:
- `GET /activities/{activity_id}`
- `GET /activities/{activity_id}/for-student`

Rendering rule:
- If `stamp_image_url` exists, show it
- If `stamp_image_url` is `null`, show the default generic stamp icon

Accessibility fallback:
- Use the rule `name` as the image label/alt text fallback

---

## Recommended React Native State Machine

Use explicit upload state instead of a single boolean.

Recommended states:
- `idle`
- `picking_image`
- `requesting_url`
- `uploading`
- `confirming`
- `saving_stamp_rule`
- `success`
- `failed`

This makes retry and button disabling much easier.

---

## UI/UX Recommendations

### Draft Activity Editor

For each stamp rule editor row or form:
- Show current preview area
- Show “Upload image” action
- Show “Replace image” action when image already exists
- Show “Remove image” action when image already exists
- Disable image editing when activity status is not `DRAFT`

### Preview Behavior

- Show local preview immediately after image pick
- Do not treat upload as complete until confirm succeeds
- For replace image flows, never call the stamp-rule PATCH endpoint with a new `stamp_image_asset_id` until the new asset confirm step succeeds
- After create/update succeeds, replace local preview source with `stamp_image_url`

### Suggested Client-Side Validation

Before calling backend:
- Accept only jpg, jpeg, png, webp
- Enforce a frontend-friendly size cap, for example 10 MB
- Optionally compress large images before upload
- Prefer square or near-square images for better stamp presentation

Backend remains the source of truth, but local validation improves UX.

---

## Error Handling Matrix

### `POST /media/presigned-url`
- `400` — invalid file type or oversized file
- `401` — token invalid/expired
- `503` — media storage unavailable

Recommended message:
- “This image can’t be uploaded right now. Please try another image or retry.”

### `PUT upload_url`
- network timeout
- expired signed URL
- wrong `Content-Type`

Recommended handling:
- discard current upload attempt
- request a fresh presigned URL

### `PATCH /media/{asset_id}/confirm`
- `401` — token invalid/expired
- `403` — current user is not uploader
- `404` — asset not found

Recommended message:
- “Upload finished, but we could not confirm the image. Please retry.”

### `POST` or `PATCH` stamp-rule endpoint
- `400` — asset not READY, asset not image, wrong org/activity scope, duplicate name, non-draft activity, or other validation error
- `403` — caller cannot manage this activity
- `404` — activity or stamp rule not found

Common backend validation messages to surface:
- “Stamp image asset must be READY before it can be attached”
- “Stamp image asset must be an image”
- “Stamp image asset tied to another activity cannot be attached to this stamp rule”
- “Stamp image asset must belong to the same organization or activity as the stamp rule”
- “Only DRAFT activities can be modified”

---

## React Native Service Blueprint

Suggested service methods:

```ts
type PresignedUploadResponse = {
  asset_id: string;
  upload_url: string;
  public_url: string;
  expires_in: number;
};

type StampRuleResponse = {
  id: number;
  activity_id: number;
  rule_type: string;
  name: string;
  description: string | null;
  stamp_image_asset_id: string | null;
  stamp_image_url: string | null;
  display_order: number;
  created_at: string;
};
```

Recommended functions:

```ts
async function requestMediaUploadUrl(input: {
  filename: string;
  content_type: string;
  file_size_bytes: number;
  organization_id?: number;
  activity_id?: number;
}): Promise<PresignedUploadResponse>

async function uploadFileToPresignedUrl(input: {
  uploadUrl: string;
  mimeType: string;
  fileUri: string;
}): Promise<void>

async function confirmMediaUpload(assetId: string): Promise<void>

async function createStampRule(activityId: number, body: {
  rule_type: string;
  name: string;
  description?: string | null;
  required_sessions?: number;
  from_session_number?: number;
  to_session_number?: number;
  dependent_on_rule_id?: number | null;
  stamp_image_asset_id?: string | null;
}): Promise<StampRuleResponse>

async function updateStampRule(activityId: number, stampRuleId: number, body: {
  name?: string;
  description?: string | null;
  stamp_image_asset_id?: string | null;
}): Promise<StampRuleResponse>
```

High-level helper:

```ts
async function uploadStampImageAndAttach(params: {
  activityId: number;
  organizationId: number;
  stampRuleId?: number;
  file: PickedImage;
  createPayload?: CreateStampRulePayload;
}): Promise<StampRuleResponse>
```

Behavior:
- request upload URL
- upload to storage
- confirm asset
- create or update stamp rule
- return final `StampRuleResponse`

---

## Suggested Screen Integration

### Create Rule Flow
- User fills rule form
- User picks image
- Frontend uploads and confirms image first
- Frontend submits create request with `stamp_image_asset_id`
- On success, insert returned rule into local activity editor state

### Edit Rule Flow
- Existing rule loads with `stamp_image_url`
- User taps replace/remove
- Replace:
  - upload + confirm new asset
  - only after confirm succeeds, call PATCH with the new `stamp_image_asset_id`
- Remove:
  - call PATCH with `stamp_image_asset_id: null`

### Activity Detail / Student View
- Use `stamp_image_url` directly from activity detail payload
- Do not attempt to reconstruct URLs from asset IDs

---

## Caching Notes

- Treat `stamp_image_url` as canonical display data from backend
- When a rule update succeeds, replace the local cached rule with the full response object
- Invalidate or refresh:
  - president manage detail query
  - president activity detail query
  - student activity detail query (`GET /activities/{activity_id}/for-student`)

---

## Testing Checklist For Frontend

- Upload image and create new stamp rule
- Create new stamp rule without image
- Replace image on an existing draft rule
- Remove image from an existing draft rule
- Retry after failed storage upload
- Retry after failed confirm step
- Show backend validation message for wrong asset state/scope
- Show generic fallback icon when `stamp_image_url` is null
- Disable image editing when activity is not `DRAFT`

---

## Final Implementation Rules

- Always follow this order: request URL -> upload -> confirm -> attach to rule
- Never attach a media asset before confirm succeeds
- Never store your own stamp image URL field in frontend models as source of truth if backend already returns `stamp_image_url`
- Always use backend-returned `stamp_image_url` for final rendering
- Use fallback generic icon when no custom image exists
