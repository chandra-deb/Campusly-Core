# Media Storage Architecture

## Overview
CAMS media storage uses Cloudflare R2 with an S3-compatible integration (`boto3`) and a relational metadata table (`media_assets`) in PostgreSQL.

## Goals
- Keep upload traffic off the API server.
- Preserve ownership and auditability.
- Support activity-specific recap galleries.
- Keep storage paths human-browsable.

## Components
| Component | Responsibility |
|------|------|
| FastAPI Media Endpoint | Auth, validation, URL issuance, status transitions |
| Media Service | Presigned URL generation, path strategy, DB writes |
| Cloudflare R2 | Binary object storage |
| PostgreSQL `media_assets` | Metadata and relationships |

## Data Relationships
`media_assets` can be linked to:

- uploader user (`uploaded_by_user_id`)
- organization (`organization_id`)
- activity (`activity_id`)

This supports both personal blog content and official organization recap assets.

## Lifecycle State
| State | Meaning |
|------|------|
| `PENDING` | URL issued, upload not yet confirmed |
| `READY` | Upload confirmed and safe to display |
| `FAILED` | Upload failed and should not be displayed |
| `ORPHANED` | Not in active use, candidate for cleanup |

## Sequence
```mermaid
sequenceDiagram
    participant FE as Frontend
    participant API as FastAPI
    participant DB as PostgreSQL
    participant R2 as Cloudflare R2

    FE->>API: POST /media/presigned-url
    API->>DB: INSERT media_assets (PENDING)
    API-->>FE: upload_url + asset_id + public_url
    FE->>R2: PUT binary using upload_url
    FE->>API: PATCH /media/{asset_id}/confirm
    API->>DB: UPDATE media_assets status=READY
    API-->>FE: MediaAssetResponse
```

## Path Strategy
Object key conventions:

- `organizations/{org_id}/activities/{activity_id}/{asset_uuid}_{filename}`
- `organizations/{org_id}/general/{yyyy}/{mm}/{asset_uuid}_{filename}`
- `users/{user_id}/{yyyy}/{mm}/{asset_uuid}_{filename}`

This enables easier manual bucket browsing and operational debugging.

## Operational Notes
- Presigned URLs are currently 5 minutes.
- Public URL is derived from `R2_PUBLIC_URL_PREFIX` + `bucket_path`.
- Missing credentials disable media upload and return `503` from API.
