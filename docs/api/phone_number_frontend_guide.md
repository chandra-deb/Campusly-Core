# Phone Number API Guide

Frontend guide for collecting and editing a student's phone number.

The phone number is used to send SMS notifications, currently for waitlist
promotions ("a spot opened up, you are now registered"). A student without a
valid phone number simply receives no SMS.

---

## 1. What changed

| Area | Change |
|---|---|
| `GET /api/auth/me` | `student_profile.phone` is now returned |
| `PATCH /api/auth/me` | Now accepts `phone` in addition to `name` |
| `PATCH /api/auth/me` | `name` is now optional (previously required) |
| `POST /api/auth/register` | Unchanged — `phone` was already accepted |

---

## 2. The phone format rule

This is the one rule that matters. Everything else follows from it.

**A stored phone number is exactly 14 characters: a `+` followed by 13 digits.**

```
+8615301593392
```

The backend normalizes whatever you send into that form. You may send any of
these and they all become `+8615301593392`:

| You send | Stored as |
|---|---|
| `+8615301593392` | `+8615301593392` |
| `8615301593392` | `+8615301593392` |
| `15301593392` | `+8615301593392` (country code added) |
| `+86 153 0159 3392` | `+8615301593392` (spaces removed) |

Rejected with `422`:

| You send | Why |
|---|---|
| `+86153015933` | 12 digits, too short |
| `+86153015933924` | 14 digits, too long |
| `008615301593392` | `00` prefix is not stripped, so 15 digits |
| `abc` | no digits |

The country code added to a bare local number is configurable on the server
(`SMS_DEFAULT_COUNTRY_CODE`, currently `+86`). Do not hardcode `+86` in the
client — always send either a full international number or a bare local number
and let the backend decide.

---

## 3. Registration

`POST /api/auth/register` already accepts an optional `phone` field.

```json
{
  "email": "student@nuist.edu.cn",
  "password": "password123",
  "name": "Chandra Deb",
  "student_id": "202353080101",
  "department": "CST",
  "year": 2,
  "phone": "+8615301593392"
}
```

| Field | Type | Required | Rules |
|---|---|---|---|
| `phone` | string \| null | No | max 20 characters |

> **Important:** the registration endpoint does **not** apply the 14-character
> rule. It only checks the 20-character length. A malformed number sent here is
> stored as-is and will silently fail to send SMS later.
>
> Until the backend is aligned, **validate the format client-side before
> submitting registration** (see the checklist in section 6).

---

## 4. Editing the phone number

```http
PATCH /api/auth/me
Authorization: Bearer <access_token>
Content-Type: application/json
```

### PATCH semantics

Only the fields you send are changed. This matters because it lets a user edit
their name without touching their phone, and vice versa.

| Body | Effect |
|---|---|
| `{"phone": "+8615301593392"}` | phone changed, name untouched |
| `{"name": "New Name"}` | name changed, phone untouched |
| `{"name": "New Name", "phone": "+8615301593392"}` | both changed |
| `{"phone": null}` | phone **cleared** |
| `{}` | rejected with `422` |

The distinction between *omitting* `phone` and sending `null` is real:

- **Omit** `phone` → leave the stored number alone.
- **Send `null`** → delete the stored number.

### Success response

`200 OK`. Returns the full `/me` payload, so replace your cached profile with it:

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "student@nuist.edu.cn",
  "name": "Chandra Deb",
  "user_type": "STUDENT",
  "is_active": true,
  "email_verified": true,
  "created_at": "2024-01-15T10:00:00Z",
  "last_login": "2024-12-03T09:30:00Z",
  "student_profile": {
    "student_id": "STU2024001",
    "department": "CST",
    "year": 3,
    "phone": "+8615301593392"
  },
  "organization_roles": []
}
```

`student_profile.phone` is `null` when no number is stored.

### Dart / Flutter

```dart
Future<Map<String, dynamic>> updateProfile(
  String accessToken, {
  String? name,
  String? phone,
  bool clearPhone = false,
}) async {
  final body = <String, dynamic>{};
  if (name != null) body['name'] = name;
  if (clearPhone) {
    body['phone'] = null;
  } else if (phone != null) {
    body['phone'] = phone;
  }

  final response = await http.patch(
    Uri.parse('$baseUrl/auth/me'),
    headers: {
      'Authorization': 'Bearer $accessToken',
      'Content-Type': 'application/json',
    },
    body: jsonEncode(body),
  );

  final decoded = jsonDecode(response.body);

  if (response.statusCode != 200) {
    throw Exception(decoded['message'] ?? 'Could not update profile');
  }

  return decoded;
}
```

Note the `clearPhone` flag. `jsonEncode` drops keys whose value is `null` only
if you build the map conditionally — so an explicit `{"phone": null}` must be
set deliberately, as above.

---

## 5. Reading the current phone

`GET /api/auth/me` returns it under `student_profile.phone`:

```json
"student_profile": {
  "student_id": "STU2024001",
  "department": "CST",
  "year": 3,
  "phone": "+8615301593392"
}
```

Use this to pre-fill the edit form. If it is `null`, show an empty field with a
prompt to add a number.

This endpoint only ever returns the authenticated user's own record, so the
phone number is safe to display here. Other endpoints that return student
profiles do not expose it.

---

## 6. Validation checklist

Validate in the client before sending, so the user gets instant feedback
instead of a round trip.

1. Strip spaces, dashes, dots and parentheses.
2. Count the digits.
3. Accept if the digit count is 13 (full international), or 11 (bare local,
   country code will be added).
4. Reject anything else with a clear message.

Suggested message: *"Enter a phone number with country code, e.g. +8615301593392."*

Also decide the empty case explicitly:

- Empty field on a profile the user is editing → send `{"phone": null}` to clear.
- Empty field at registration → omit `phone` entirely.

---

## 7. Errors

| Status | Meaning | Body |
|---|---|---|
| `200` | Success | Full `/me` payload |
| `401` | Missing, invalid, or expired token | `{"error": "Authentication Error", "message": "..."}` |
| `400` | Business validation failed | `{"error": "Validation Error", "message": "..."}` |
| `422` | Request body invalid (bad phone length, empty body, unknown field) | FastAPI validation response |

For `422`, the useful text is in `detail[0].msg`, for example:

```json
{
  "detail": [
    {
      "type": "value_error",
      "loc": ["body", "phone"],
      "msg": "Value error, Phone number must be 13 digits including the country code, e.g. +8615301593392"
    }
  ]
}
```

On `401`, refresh the access token and retry once before sending the user back
to login.

---

## 8. UX notes

- Make the phone field **optional** everywhere. It is not required to register
  or to use the app.
- Explain *why* it is being asked: "Used to text you when a spot opens up from
  a waitlist." Students are more likely to fill it in when the benefit is clear.
- Show the stored value in international form (`+8615301593392`) so the user can
  see what was saved.
- Offer a "remove number" action on the edit screen. It maps to
  `{"phone": null}`.
- Do not block registration on a missing phone number.

---

## 9. Open item for the backend

The registration endpoint does not yet share the 14-character validation that
`PATCH /api/auth/me` uses. Until it does, a number that passes registration can
still be unusable for SMS. Client-side validation covers the gap, but the two
endpoints should be aligned.
