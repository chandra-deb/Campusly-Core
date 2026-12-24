# Messaging Speech-to-Text API (`POST /api/messaging/transcribe`)

> Stateless speech-to-text endpoint for voice input across Campusly messaging
> (group chats, direct messages, and Personal Assistant DM).
> Implementation: `app/api/endpoints/messaging.py` and `app/ai/speech.py`.

## 1. Overview

Clients record a short voice note on H5 (`MediaRecorder`) or Android `app-plus`
(`uni.getRecorderManager()`) and upload the audio to CAMS Core. Core verifies
the user session, classifies the container strictly by magic bytes, enforces a
per-user sliding-window rate limit, and forwards the bytes to the configured
OpenAI-compatible `/audio/transcriptions` upstream (Groq `whisper-large-v3-turbo`
by default).

- Provider keys live only in backend configuration (`STT_API_KEY`). Clients never
  hold or transmit upstream credentials.
- Completely stateless: no audio bytes, upload IDs, or transcripts are stored.
  Every response sets `Cache-Control: no-store`.
- Authentication runs inside a short, self-closing DB session so zero PostgreSQL
  connections stay open during upstream STT requests.

## 2. Endpoint

```http
POST /api/messaging/transcribe
Authorization: Bearer <access_token>
Content-Type: multipart/form-data; boundary=----...
```

Requires `MESSAGING_ENABLED=true` and `STT_BASE_URL` configured on Core.

### Multipart fields

| Field | Type | Required | Notes |
|---|---|:---:|---|
| `file` | file | Yes | Audio container identified by magic bytes: WebM, MP4/M4A (excluding image brands like HEIC/AVIF), WAV, Ogg, FLAC, or MP3. Forwarded upstream with a canonical filename (`recording.<ext>`). |
| `language` | text | No | Optional ISO-639-1 / BCP-47 hint (`en`, `zh`, `zh-CN` -> `zh`). Omit or pass `auto` for automatic detection. |
| `prompt` | text | No | Short public context hint (e.g. `Campusly` + activity titles), whitespace-collapsed and capped at 224 chars. |
| `model` | text | No | Accepted for compatibility and ignored; pinned server-side to `STT_MODEL`. |
| `response_format` | text | No | Accepted for compatibility and ignored; forced server-side to `text`. |

### Success response (`200 OK`)

```json
{ "transcript": "Do we need to bring a laptop?" }
```

An empty `transcript` indicates no speech was detected.

### Error responses

All errors return `Cache-Control: no-store` and the standard CAMS JSON envelope
`{"error": "...", "message": "..."}`:

| Status | `error` | When |
|---|---|---|
| `400` | `Validation Error` | Missing/empty file, non-audio magic bytes, or invalid `language` |
| `400` | `Transcription Failed` | Upstream provider rejected the audio |
| `401` / `403` | Auth error | Missing/expired/invalid Bearer access token |
| `413` | `Payload Too Large` | Upload exceeds `STT_MAX_AUDIO_BYTES` (default 25 MB) |
| `429` | `Rate Limited` | Per-user `STT_RATE_LIMIT_PER_MINUTE` exceeded or upstream 429; includes `Retry-After` header (CORS-exposed) and `details.retry_after` when available |
| `502` | `Transcription Service Unavailable` | Upstream unreachable, timed out, or returned 5xx |
| `503` | `Transcription Unavailable` / `Service Unavailable` | `MESSAGING_ENABLED=false` or `STT_BASE_URL` unset |

## 3. Configuration (`.env`)

```dotenv
STT_BASE_URL=https://api.groq.com/openai/v1
STT_API_KEY=...
STT_MODEL=whisper-large-v3-turbo
STT_TIMEOUT_SECONDS=30
STT_MAX_AUDIO_BYTES=26214400
STT_RATE_LIMIT_PER_MINUTE=20
```
