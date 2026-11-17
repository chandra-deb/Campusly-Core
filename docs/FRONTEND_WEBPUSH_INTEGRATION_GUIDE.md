# Frontend Integration Guide: Browser Push Notifications (Webpushr)

> **Audience:** Web / H5 frontend team. Framework-agnostic.
> This document describes the **one** thing the frontend must do for the
> backend's one-by-one browser push to work, and the rules around it. It is
> derived from the authoritative backend code:
> `app/services/webpushr_service.py`, `app/services/notification_service.py`,
> and `app/core/config.py`.
>
> **Mobile/Flutter apps are not covered** — Webpushr is a *browser* push
> provider and requires the Webpushr JavaScript snippet on a web page. Mobile
> push would need a separate provider.

---

## 1. Overview

The backend sends browser push notifications **one recipient at a time**,
addressed by a stable custom attribute on the Webpushr subscriber:

```
cams_user_id = <CAMS User.id (UUID string)>
```

For **per-user** pushes the backend computes recipients from its own database
at send time (so there is no stale targeting data), then calls Webpushr's
`POST /v1/notification/send/attribute` with
`{"attribute": {"cams_user_id": "<user id>"}}`.

Activity-publication announcements instead use a single Webpushr broadcast
(`POST /v1/notification/send/all`). That reaches **every Webpushr subscriber**,
not only students — no backend recipient query is involved.

**There are no new backend endpoints for the frontend to call, and no API keys
for the frontend to handle.** Your only job is to make sure every subscribed
browser is tagged with the logged-in user's CAMS `User.id`.

Two events currently trigger a push:
- **Waitlist promotion** — sent alongside the existing SMS to that one student.
- **Activity published** — broadcast to **all Webpushr subscribers** (one API
  call, `POST /v1/notification/send/all`) when a president publishes a new
  activity. This is not limited to students, because the broadcast endpoint
  cannot be filtered by our database.

More events can be added later without any frontend changes as long as this
tag is correct.

On the backend, all pushes go through a single queue that delivers **one
notification per second** (configurable) and retries Webpushr `rate_limit`
responses, so bursts — including a full-student broadcast — drain safely
instead of being rejected.

---

## 2. What the frontend must do

### Step 1 — Load the Webpushr JS snippet

Install the standard Webpushr JavaScript snippet from the Webpushr dashboard
(**Integration → Install / Manual Integration**) in the web app's HTML shell.
It handles the opt-in prompt and the browser subscription for you. No changes
to that flow are needed for CAMS.

### Step 2 — Tag the subscriber with the CAMS user id

After the user's identity is known, call:

```js
webpushr('attributes', { cams_user_id: user.id });
```

`user.id` must be the **CAMS `User.id` UUID** — the value returned by the auth
/`me` endpoint and stored in your auth state. It is **not**:

- the university student ID (e.g. `2023123456`),
- the numeric internal `Student.id`,
- the user's email or name.

The backend reads `student.user_id` (the User UUID) when it sends, so the tag
must match exactly.

Call the tagging function in **all** of these situations:

| When | Why |
|---|---|
| Right after login | User identity first becomes known |
| When the auth session is restored on page load | SPA reload / new tab |
| After the `me` / profile request resolves in an already-loaded page | Covers late-loading auth state |
| After an account switch (logout → login as someone else, same browser) | Prevents pushes going to the previous account |
| If the Webpushr subscription is created after login | The subscriber did not exist at first tag time |

A small helper makes this easy to call from all those places:

```js
export function tagWebpushrUser(user) {
  // Webpushr is browser-only and the script may not be ready yet.
  if (typeof window === 'undefined' || !window.webpushr || !user?.id) return false;
  window.webpushr('attributes', { cams_user_id: user.id });
  return true;
}
```

If the Webpushr script can load **after** your auth bootstrap, also define the
dashboard's ready callback before the snippet so the tag is applied as soon as
the library appears:

```html
<script>
  function _webpushrScriptReady() {
    const user = window.__CAMS_CURRENT_USER__; // set by your app once auth resolves
    if (user && user.id) {
      webpushr('attributes', { cams_user_id: user.id });
    }
  }
</script>
<!-- Paste the Webpushr JS snippet supplied by the dashboard here -->
```

Calling the tag twice is harmless — Webpushr simply overwrites the value for
that key.

### Step 3 — Verify

In the Webpushr dashboard, open the subscriber's record / **Logs** and confirm
the custom attribute `cams_user_id` equals the logged-in user's UUID. You can
also check in DevTools that `window.webpushr` exists and there are no console
errors from the snippet. End-to-end confirmation: enable Webpushr in the
backend, trigger a waitlist promotion, and confirm the browser receives the
push.

---

## 3. Rules and gotchas

- **Attributes are per-browser, not per-user.** If a student is subscribed in
  Chrome on a laptop and Safari on a phone, those are two separate Webpushr
  subscribers with two separate attribute sets. Both browsers must run the
  tagging code when that user logs in. Each browser only receives its own
  pushes.

- **One value per key; no status flags.** Only one value is stored for
  `cams_user_id`, and a new value overwrites the old one. Do **not** try to
  store activity status here (e.g. `activity_123_status`). The backend owns all
  targeting decisions and computes cohorts from its own database.

- **Always re-tag on account switch.** A shared browser that logs out and back
  in as a different user will otherwise keep the previous `cams_user_id`, and
  that previous user would receive pushes intended for the new one.

- **If the tag is missing or wrong, nothing crashes.** No subscriber matches
  the attribute, so the push is silently not delivered. There is no error
  surfaced to the frontend — verification in the dashboard is the only way to
  catch it.

- **Do not call the Webpushr REST API from the frontend.** The API key and
  auth token are backend-only secrets, and Webpushr's API is rate-limited to
  1 request/second. All sending goes through the backend.

- **Push is best-effort.** There is no delivery receipt or read status exposed
  to the client. The existing SMS on waitlist promotion is unaffected by
  push success or failure.

---

## 4. Backend contract (for reference)

| Item | Value |
|---|---|
| Per-user endpoint | `POST https://api.webpushr.com/v1/notification/send/attribute` |
| Per-user payload | `{ "attribute": { "cams_user_id": "<CAMS User.id>" } }` |
| Broadcast endpoint | `POST https://api.webpushr.com/v1/notification/send/all` (no targeting attribute) |
| Config flag | `WEBPUSHR_ENABLED` (default `false` → payload only logged) |
| Credentials | `WEBPUSHR_KEY`, `WEBPUSHR_AUTH_TOKEN` (backend env only) |
| Attribute key override | `WEBPUSHR_USER_ID_ATTRIBUTE` (default `cams_user_id`) |
| Low-level service | `app/services/webpushr_service.py` |
| Event hooks | `app/services/notification_service.py` (waitlist promotion, activity published) |

No request/response schema is exposed to the frontend — this is a server-side
integration with an external provider. The frontend only supplies the tag.

---

## 5. Rollout checklist

- [ ] Webpushr JS snippet installed in the web app shell.
- [ ] `tagWebpushrUser(user)` called after login, after session restore, and
      after the `me` request resolves.
- [ ] Re-tagging happens on account switch in the same browser.
- [ ] `_webpushrScriptReady` fallback in place if the script loads after auth.
- [ ] Verified in the Webpushr dashboard that `cams_user_id` equals the CAMS
      User UUID.
- [ ] Backend has `WEBPUSHR_ENABLED=true` and valid credentials set in the
      target environment (`.env.example` has placeholders).

---

## 6. Out of scope for this MVP

- No segment or cohort grouping — per-user pushes are one-by-one; the only
  broadcast is activity publication to all subscribers.
- No push preference UI or unsubscribe handling beyond Webpushr's own
  browser-level controls.
- No push history, delivery stats, or status polling exposed to the frontend.
- No mobile (Flutter) push support.
