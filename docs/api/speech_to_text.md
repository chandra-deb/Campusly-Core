# Speech-to-Text API — Frontend Contract

> Audience: H5 / frontend developers integrating microphone input into the
> President AI chat. Backend implementation: `app/ai/api/routes.py` and
> `app/ai/providers/openai_compat.py`.

## 1. Overview

The browser records a short voice note and uploads it to our backend. The
backend forwards it to a server-side speech-to-text provider (Groq's
`whisper-large-v3-turbo` by default) and returns the transcript.

- The provider API key lives only in backend configuration. **Never send a
  provider key from the browser.**
- The endpoint is **stateless**: no audio, upload IDs, or transcripts are stored.
  Retry simply uploads the same bytes again as a new request.
- Same base URL as every other endpoint: `/api`.

### Changes from the earlier draft contract

Please note these differences — they are intentional and final:

| Earlier draft | Implemented contract |
|---|---|
| `text/plain` success body | JSON: `{"transcript": "..."}` |
| Raw-text error bodies | JSON envelope: `{"error": "...", "message": "..."}` |
| President-only auth implied | Any authenticated user (Bearer access token) |
| `model` / `response_format` required | Accepted for compatibility but **ignored**; the backend pins its own values |
| Content-Type / `.webm` filename trusted | Ignored — audio is identified from its magic bytes |

## 2. Endpoint

```http
POST /api/ai/transcribe
Authorization: Bearer <access_token>
Content-Type: multipart/form-data; boundary=----...
```

- **Auth:** required — the same access token used for `POST /api/ai/chat`.
  Any active user may call it; no president role or `?org_id=` is needed.
- **Content type:** `multipart/form-data` (do **not** set `Content-Type`
  manually in `fetch` — the browser must add the boundary).
- **Timeout:** 30 seconds upstream.

### Request parts

| Part | Type | Required | Notes |
|---|---|:---:|---|
| `file` | file | ✅ | The audio blob. Supported containers: WebM (Chrome), MP4/M4A (Safari), WAV, Ogg, FLAC, MP3. |
| `language` | text | — | ISO-639-1 code, e.g. `en`. Forwarded upstream when present; improves accuracy and latency. |
| `prompt` | text | — | Short context hint, e.g. `Campusly`. Forwarded, capped at 224 characters. |
| `model` | text | — | Accepted for compatibility, ignored. Upstream model is pinned server-side. |
| `response_format` | text | — | Accepted for compatibility, ignored. Upstream is always forced to plain text. |

**File validation (server-side):**

- Must be present and non-empty.
- Must be 25 MB (26,214,400 bytes) or smaller.
- Must contain recognizable audio bytes. The filename and the declared
  `Content-Type` are **not** trusted — Chrome's Opus-in-WebM and Safari's
  Opus-in-MP4 both work. A text file renamed to `recording.webm` is rejected.

### Success response

```http
HTTP/1.1 200 OK
Content-Type: application/json
```

```json
{ "transcript": "You have three activities this week." }
```

The transcript is already trimmed. An empty string means no speech was
detected — ask the user to try again.

### Error responses

All errors are JSON (this matches the rest of CAMS), with a short,
human-readable `message`. Always read `message`; also read `detail` as a
fallback for framework-generated auth errors.

```json
{ "error": "Validation Error", "message": "Audio file is missing or empty" }
```

| Status | `error` | `message` | When |
|---|---|---|---|
| `400` | `Validation Error` | `Audio file is missing or empty` | No `file` part or zero-byte upload |
| `400` | `Validation Error` | `Unsupported audio type` | Bytes are not recognizable audio |
| `400` | `Transcription Failed` | `Transcription failed` | Provider rejected the request |
| `401` / `403` | `Authentication Error` / framework | `...` / `Not authenticated` | Invalid/expired/missing access token |
| `413` | `Payload Too Large` | `Audio file too large` | Over the 25 MB cap |
| `429` | `Rate Limited` | `Rate limited, please try again shortly` | Provider rate limit |
| `502` | `Transcription Service Unavailable` | `Transcription service unavailable` | Provider unreachable, timed out, or 5xx |

> When the `Authorization` header is absent, FastAPI returns
> `403 {"detail":"Not authenticated"}`. Parse with
> `body.message ?? body.detail` to cover both shapes.

Suggested user-facing hints:

| Status | Hint |
|---|---|
| `401` / `403` | "Please sign in again." |
| `0` (network error / CSP) | "The request never reached our server (network or CSP)." |
| `400` | "Please record for at least a second." |
| `413` | "Recording is too long." |
| `429` | "Rate limited — please try again shortly." |
| `502` | "Temporarily unavailable — use Retry." |

## 3. Reference client (TypeScript)

```ts
type TranscribeOptions = {
  language?: string;
  prompt?: string;
  signal?: AbortSignal;
};

class TranscribeError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function transcribeAudio(
  blob: Blob,
  accessToken: string,
  opts: TranscribeOptions = {},
): Promise<string> {
  const form = new FormData();
  form.append('file', blob, 'recording.webm');
  if (opts.language) form.append('language', opts.language);
  if (opts.prompt) form.append('prompt', opts.prompt);

  const res = await fetch('/api/ai/transcribe', {
    method: 'POST',
    headers: { Authorization: `Bearer ${accessToken}` }, // no Content-Type!
    body: form,
    signal: opts.signal,
  });

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new TranscribeError(res.status, body.message ?? body.detail ?? `HTTP ${res.status}`);
  }
  return (body.transcript ?? '').trim();
}
```

curl equivalent:

```bash
curl -X POST http://localhost:8000/api/ai/transcribe \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -F "file=@recording.webm" \
  -F "language=en"
```

## 4. Retry model

```text
record → upload → success → transcript goes into the chat draft
              ↘ failure → keep the Blob, show error + [Retry]
                           → [Retry] re-uploads the SAME bytes
```

- The backend keeps no state, so Retry is always a fresh provider call and
  works for both failure modes: the upload never arrived, or it arrived but the
  provider failed.
- On success or **Dismiss**, discard the retained blob. Closing the chat also
  discards it.
- The user never has to re-record what they said.

## 5. Before you ship

- [ ] `POST /api/ai/transcribe` with a WebM/WAV blob returns
      `200 {"transcript": "..."}`.
- [ ] Missing/empty file → `400` with a JSON `message`.
- [ ] Oversized file → `413`; non-audio bytes → `400`.
- [ ] Invalid/expired token → `401`/`403` (same as `/api/ai/chat`).
- [ ] Network failure ([Retry]) re-uploads the original blob.
- [ ] No provider key or credential is ever present in a client bundle.

Notes: there is currently no per-user rate limit on this endpoint; Retry is a
billed provider call on every attempt, so a simple client-side cooldown after
`429` is recommended.
