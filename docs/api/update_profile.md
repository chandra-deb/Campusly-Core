# Update Profile Name API

Simple guide for the frontend team to let a student change their display name
(username) from the profile screen.

## Endpoint

```http
PATCH /api/auth/me
```

The endpoint updates the authenticated user's display name. No other profile
fields can be changed through this API.

## Authentication

Send the normal JWT access token:

```http
Authorization: Bearer <access_token>
```

## Request Body

```json
{
  "name": "New Display Name"
}
```

| Field | Type | Required | Rules |
|---|---|---|---|
| `name` | string | Yes | 2–100 characters; leading/trailing spaces are removed |

## Success Response

Status: `200 OK`

Returns the same payload as `GET /api/auth/me`, with the updated name.

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "student@nuist.edu.cn",
  "name": "New Display Name",
  "user_type": "STUDENT",
  "is_active": true,
  "email_verified": true,
  "created_at": "2024-01-15T10:00:00Z",
  "last_login": "2024-12-03T09:30:00Z",
  "student_profile": {
    "student_id": "STU2024001",
    "department": "CST",
    "year": 3
  },
  "organization_roles": []
}
```

After a successful response, replace the cached profile with this object.

## Errors

| Status | Meaning | Response |
|---|---|---|
| `401` | Missing, invalid, or expired token | `{ "error": "Authentication Error", "message": "..." }` |
| `400` | Name failed business validation | `{ "error": "Validation Error", "message": "..." }` |
| `422` | Request body is missing `name` or violates the 2–100 character rule | FastAPI validation response |

## Example

```bash
curl -X PATCH "http://localhost:8000/api/auth/me" \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "New Display Name"}'
```

### Dart / Flutter

```dart
Future<Map<String, dynamic>> updateName(
  String accessToken,
  String newName,
) async {
  final response = await http.patch(
    Uri.parse('$baseUrl/auth/me'),
    headers: {
      'Authorization': 'Bearer $accessToken',
      'Content-Type': 'application/json',
    },
    body: jsonEncode({'name': newName}),
  );

  final body = jsonDecode(response.body);

  if (response.statusCode != 200) {
    throw Exception(body['message'] ?? 'Could not update profile name');
  }

  return body;
}
```

## Frontend Flow

1. Load the current profile with `GET /api/auth/me`.
2. Pre-fill the name field with `profile.name`.
3. Validate locally: non-empty, 2–100 characters.
4. Send `PATCH /api/auth/me` with `{ "name": "<new name>" }`.
5. On success, update the local profile from the response.
6. On `401`, refresh the access token or send the user back to login.
