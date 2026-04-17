# Flutter Multitrack Registration Guide (No Team Registration)

Target Audience: Flutter Frontend Team  
Backend Scope: Multitrack registration with questionnaire and approval flow  
Out of Scope (for now): Team registration endpoints and team-mode tracks

---

## 1. What This Feature Adds

This feature allows one activity to have multiple registration tracks. Each track can have:

- its own capacity and waitlist policy
- its own questionnaire schema
- either direct registration or approval-required registration

Examples:

- General Attendance (direct register)
- Volunteer Application (requires approval)
- Competition Applicant (requires approval + custom questionnaire)

---

## 2. Scope You Should Implement Now

Implement:

- Track listing for students
- Dynamic questionnaire rendering
- Register with track and answers
- Pending approval UX and answer editing
- Standard withdraw and leave waitlist actions
- President/Admin review UI for pending applications (optional if your frontend includes organizer panel)

Ignore for now:

- Team registration endpoints
- Team creation/join/submit flows

Important rule:

- Do not allow students to choose tracks where `team_mode_enabled == true`.
- Either hide these tracks or show them as disabled with message: "Team registration is not supported yet in this app version."

---

## 3. Backend Architecture You Need to Know

There are two registration execution paths behind the same endpoint:

1. Atomic path (legacy/default)
- Triggered when `POST /activities/{activity_id}/register` is called without request body.
- Uses Redis + Lua for ultra-high concurrency.

2. Track path (what you should use for this feature)
- Triggered when `POST /activities/{activity_id}/register` includes body:
  - `track_id`
  - `answers`
- Uses DB track-aware logic (capacity, waitlist, approval) and questionnaire validation.

Frontend instruction for multitrack:

- Always send request body with `track_id` and `answers`.

### 3.1 Do We Need to Decide "Body or No Body"?

Short answer: for this feature rollout, no decision is needed.

- Always call `GET /api/activities/{activity_id}/tracks` before registration.
- Always register with body: `{ "track_id": ..., "answers": {...} }`.
- Even if there is only one track and no questions, still send body with `answers: {}`.

Why this is safe:

- Backend creates a default `General` track for activities.
- Backend also blocks publish if no active track exists.

Practical edge case:

- If all active tracks are `team_mode_enabled == true` and team registration is out of scope,
  do not show a functional Register button. Show a message like:
  "This activity currently supports team registration only."

---

## 4. Endpoints You Will Use

### Student-facing

1. Get activity details with student status  
`GET /api/activities/{activity_id}/for-student`

Use this as the source of truth for:

- `registration_status.user_state`
- `registration_status.activity_state`
- action flags under `registration_status.actions`
- `registration_status.is_pending`

2. List tracks for activity  
`GET /api/activities/{activity_id}/tracks`

- Returns only active tracks by default.
- Any authenticated user can call this.

3. Register with track  
`POST /api/activities/{activity_id}/register`

Body:

```json
{
  "track_id": 12,
  "answers": {
    "why_join": "I have volunteer experience",
    "shift": "Morning"
  }
}
```

Optional query:

- `?invite=<token>` for org-member invite priority

4. Update my pending answers  
`PATCH /api/activities/{activity_id}/registrations/me/pending-answers`

Body:

```json
{
  "answers": {
    "why_join": "Updated answer"
  }
}
```

5. Withdraw  
`POST /api/activities/{activity_id}/withdraw`

6. Leave waitlist  
`POST /api/activities/{activity_id}/waitlist/leave`

### Organizer-facing (President/Admin)

1. List pending applications  
`GET /api/activities/{activity_id}/registrations/pending?track_id=<optional>`

2. Approve application  
`POST /api/activities/{activity_id}/registrations/{registration_id}/approve`

Body:

```json
{
  "note": "Approved"
}
```

3. Reject application  
`POST /api/activities/{activity_id}/registrations/{registration_id}/reject`

Body:

```json
{
  "reason": "Missing required experience details"
}
```

4. Track management (if organizer UI supports it)
- `GET /api/activities/{activity_id}/tracks?include_inactive=true`
- `POST /api/activities/{activity_id}/tracks`
- `PATCH /api/activities/{activity_id}/tracks/{track_id}`

---

## 5. Data Contracts You Should Model in Flutter

## 5.1 Track model

From `RegistrationTrackResponse`:

- `id`
- `name`
- `description`
- `display_order`
- `is_active`
- `requires_approval`
- `max_participants`
- `has_waitlist`
- `waitlist_max`
- `questionnaire_schema`
- `team_mode_enabled`

### 5.2 Questionnaire schema

`questionnaire_schema` structure:

```json
{
  "title": "Volunteer Form",
  "description": "Tell us about your experience",
  "questions": [
    {
      "id": "why_join",
      "label": "Why do you want to join?",
      "type": "long_text",
      "required": true,
      "help_text": "2-3 sentences",
      "min_length": 20,
      "max_length": 500
    },
    {
      "id": "shift",
      "label": "Preferred shift",
      "type": "single_choice",
      "required": true,
      "options": ["Morning", "Afternoon", "Evening"]
    }
  ]
}
```

Supported field types:

- `text`
- `long_text`
- `single_choice`
- `multi_choice`
- `number`
- `boolean`

### 5.3 Registration response

Registration call returns `RegistrationAtomicResponse` with `status` as string.
For multitrack flow, expected statuses are:

- `REGISTERED`
- `WAITLIST`
- `PENDING_APPROVAL`

---

## 6. UI State Machine (Student)

Use `GET /for-student` response as the authoritative state model.

Primary states you should handle:

1. `NOT_REGISTERED`
- If `actions.can_register == true`, show track picker + questionnaire form.
- If false, show reason using `activity_state`.

2. `PENDING_APPROVAL`
- Show "Application submitted" status.
- Show answer summary.
- Allow edit answers button until registration close.

3. `REGISTERED`
- Show success status and selected track info.
- Enable withdraw only when `actions.can_withdraw == true`.

4. `WAITLISTED`
- Show waitlist position when provided.
- Enable leave waitlist only when `actions.can_leave_waitlist == true`.

5. `REJECTED`
- Show rejection state and support contact guidance.
- Do not show register action (backend blocks re-apply in current rule set).

6. `PREVIOUSLY_WITHDRAWN` / `PREVIOUSLY_LEFT_WAITLIST`
- Show final state message.
- Do not show register action.

`is_pending` handling:

- Keep existing "syncing" UX behavior for Redis-backed states.
- Use backend action booleans as final authority for button enabled/disabled.

---

## 7. Dynamic Questionnaire Rendering Rules

For each selected track:

1. Read `questionnaire_schema.questions`.
2. Render fields by `type`.
3. Build `answers` map keyed by question `id`.
4. Submit only ids that exist in schema.
5. Ensure required fields are not empty.

Recommended client-side checks:

- Required
- Type shape
- `single_choice` option validity
- `multi_choice` option validity

Note:

- Backend is authoritative. Always display backend validation message on failure.

---

## 8. Suggested Student Flow

1. Open activity detail page.
2. Call `GET /for-student`.
3. If user can register:
- Call `GET /tracks`
- Filter out `team_mode_enabled == true`
- If no non-team tracks remain, disable Register and show team-only message
- If one non-team track remains, auto-select it
- If multiple non-team tracks remain, let student choose one
- Render selected track questionnaire
4. Submit register request with `track_id` + `answers` (always send body).
5. Handle response by status:
- `REGISTERED`: show success
- `WAITLIST`: show position
- `PENDING_APPROVAL`: show pending review card
6. Refresh `GET /for-student` after mutation.

---

## 9. Suggested Organizer Flow (If Applicable)

1. Open pending review page.
2. Call `GET /registrations/pending`.
3. Show applicant details:
- Student info
- Track name
- Submitted answers
4. Approve or reject:
- Approve endpoint with optional note
- Reject endpoint with required reason
5. Refresh pending list and stats.

---

## 10. Error Handling Contract

Backend returns structured error responses like:

```json
{
  "error": "Validation Error",
  "message": "Track is full and does not have a waitlist."
}
```

Common status codes:

- `400` Validation Error
- `403` Authorization Error
- `404` Not Found
- `409` Conflict Error

Frontend recommendation:

- Show `message` directly to user in toast/banner/dialog.
- For `409`, show non-destructive warning and keep current form values.

---

## 11. Integration Checklist

Student app:

- [ ] Add track list API integration
- [ ] Filter/disable `team_mode_enabled` tracks
- [ ] Add dynamic questionnaire renderer
- [ ] Send `track_id` + `answers` in register call
- [ ] Handle `PENDING_APPROVAL` state in registration result
- [ ] Add pending-answer edit screen using patch endpoint
- [ ] Respect action booleans from `/for-student` for withdraw/waitlist actions

Organizer app (optional):

- [ ] Add pending applications list
- [ ] Add approve action
- [ ] Add reject action with required reason
- [ ] Add track filter in pending screen

---

## 12. QA Scenarios You Should Test

1. Direct track with open capacity -> status `REGISTERED`.
2. Direct track full with waitlist enabled -> status `WAITLIST`.
3. Direct track full with no waitlist -> validation error.
4. Approval-required track -> status `PENDING_APPROVAL`.
5. Pending answer edit before close -> success.
6. Pending answer edit after close -> validation error.
7. Re-submit registration when already pending/registered -> conflict.
8. Attempt to select team-mode track -> blocked in UI.

---

## 13. Known Current Limitations (Important)

1. Team registration is not included in this rollout.
2. Multitrack flow is DB-driven; atomic Redis path is still activity-level fallback.
3. Re-apply after rejection is currently blocked by backend business rule.

If product decides to allow re-apply after rejection, backend and frontend flow must both be updated.
