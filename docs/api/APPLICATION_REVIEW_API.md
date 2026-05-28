# Application Review API

## Overview
Endpoints for presidents to review student registration applications that require approval. These endpoints handle questionnaire-based registration workflows where presidents must approve or reject applications before students are registered.

---

## Background: Questionnaire Registration Flow

Some activities require students to submit a **questionnaire application** instead of instant registration. This allows presidents to evaluate responses before confirming participation.

**Flow:**
1. Student submits application with questionnaire answers via `register-application` endpoint
2. Application enters `PENDING_APPROVAL` status
3. President reviews the application and approves/rejects
4. If approved: Student moves to `REGISTERED` (or `WAITLIST` if capacity full)
5. If rejected: Student stays in `REJECTED` state and can reapply

---

## Endpoints

### POST /api/activities/{activity_id}/registrations/{registration_id}/review
**Summary:** Review a student's registration application

**Auth:** President or Admin (activity owner) 🔐

**Permission:** User must be the president or admin of the activity

**Description:** 
Approves or rejects a pending registration application. If approved and capacity allows, the student is registered. If capacity is full and waitlist is enabled, the student is added to the waitlist instead.

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| activity_id | int | ID of the activity |
| registration_id | int | ID of the registration record to review |

**Request Body:**
```json
{
  "is_approved": true,
  "review_note": "Great qualifications! We're excited to have you."
}
```

**Request Schema:**
| Field | Type | Required | Max Length | Description |
|-------|------|----------|-----------|-------------|
| is_approved | boolean | ✅ Yes | N/A | `true` to approve, `false` to reject |
| review_note | string | ❌ No | 1000 chars | Optional feedback for the student |

**Response:** `200 OK`
```json
{
  "success": true,
  "message": "Application review processed successfully.",
  "status": "REGISTERED"
}
```

**Response Fields:**
| Field | Type | Description |
|-------|------|-------------|
| success | boolean | `true` if review was processed |
| message | string | Human-readable confirmation message |
| status | string | Final status: `REGISTERED`, `WAITLIST`, or `REJECTED` |

---

## Status Outcomes

### If Approved ✅
- **Capacity available:** Student moves to `REGISTERED`
- **Capacity full + waitlist enabled:** Student moves to `WAITLIST` (questionnaire answers preserved)
- **Capacity full + no waitlist:** Error `400` — Cannot approve

### If Rejected ❌
- Student record moves to `REJECTED` status
- Cannot re-apply (must contact president to change status)

---

## Error Responses

### 400 Bad Request
**When:**
- Application cannot be approved (capacity full, no waitlist)
- Registration is not in `PENDING_APPROVAL` status
- Activity not found

**Example:**
```json
{
  "detail": "Cannot approve: Activity has reached maximum participants capacity and waitlist is not enabled"
}
```

### 403 Forbidden
**When:**
- User is not the president/admin of the activity
- User lacks sufficient permissions

**Example:**
```json
{
  "detail": "You do not have permission to manage this activity"
}
```

### 404 Not Found
**When:**
- Activity does not exist
- Registration record does not exist

**Example:**
```json
{
  "detail": "Registration not found"
}
```

---

## Usage Examples

### Example 1: Approving an Application (Success)

**Request:**
```http
POST /api/activities/42/registrations/156/review
Authorization: Bearer <president_token>
Content-Type: application/json

{
  "is_approved": true,
  "review_note": "Excellent responses! We'd love to have you participate."
}
```

**Response (Student Registered):**
```json
{
  "success": true,
  "message": "Application review processed successfully.",
  "status": "REGISTERED"
}
```

---

### Example 2: Rejecting an Application

**Request:**
```http
POST /api/activities/42/registrations/156/review
Authorization: Bearer <president_token>
Content-Type: application/json

{
  "is_approved": false,
  "review_note": "We received many strong applications. Thank you for applying!"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Application review processed successfully.",
  "status": "REJECTED"
}
```

---

### Example 3: Approval with Waitlist (Capacity Full)

**Request:**
```http
POST /api/activities/42/registrations/156/review
Authorization: Bearer <president_token>
Content-Type: application/json

{
  "is_approved": true,
  "review_note": "Great application! Activity is full, but you're on the waitlist."
}
```

**Response:**
```json
{
  "success": true,
  "message": "Application review processed successfully.",
  "status": "WAITLIST"
}
```

---

## Implementation Guide for Frontend

### Prerequisites
1. Obtain a valid JWT token for a user with president/admin permissions
2. Have the `activity_id` and `registration_id` from the pending application

### Workflow
1. Fetch the registration record to display application details and questionnaire answers
2. Show approval/rejection form to the president
3. On submit, call this endpoint
4. Handle response and show success/error message

### Key Points
- **Atomic operation:** Review is processed immediately in the database
- **Capacity check:** System automatically handles waitlist if capacity is full
- **Audit trail:** The president's ID is recorded in the `reviewed_by` field along with timestamp
- **No retry logic needed:** Endpoint is idempotent for the same data

### Example Frontend Code (JavaScript/TypeScript)

```typescript
async function reviewApplication(
  activityId: number,
  registrationId: number,
  isApproved: boolean,
  reviewNote?: string,
  token: string
): Promise<ReviewResponse> {
  const response = await fetch(
    `/api/activities/${activityId}/registrations/${registrationId}/review`,
    {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        is_approved: isApproved,
        review_note: reviewNote || null
      })
    }
  );

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.detail || 'Failed to review application');
  }

  return response.json();
}
```

---

## Related Endpoints

| Endpoint | Purpose |
|----------|---------|
| `POST /api/activities/{id}/register-application` | Student submits a questionnaire application |
| `GET /api/activities/{id}/registrations` | President lists all registrations for review |
| `POST /api/activities/{id}/cancel-student` | President cancels a registration |

---

## Notes for Developers

- **Questionnaire Validation:** The application must already have valid questionnaire answers (validated at submission time)
- **Locking Strategy:** Uses database row-level locks (FOR UPDATE) to prevent race conditions during capacity checks
- **Waitlist Conversion:** If approved but full, the registration record is deleted and a new waitlist entry is created automatically
- **Timestamps:** `reviewed_at` is set to current UTC time automatically
