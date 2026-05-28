# Delegated Reviewers (Trainers/Instructors) API

## Overview
Some activities require evaluations or registration approvals but cannot be managed entirely by the organization's President. To solve this, the backend supports a secure **"Email Allowlist"** (`reviewer_emails`) for each Activity. 

Users (students) who register an account with an email matching the `reviewer_emails` list are automatically granted **Reviewer/Trainer privileges** for that specific Activity.

These privileges allow them to:
- Access the list of registrations (`GET /api/activities/{activity_id}/registrations`)
- Approve or reject pending applications (`POST /api/activities/{activity_id}/registrations/{registration_id}/review`)
- Manage attendance windows and records for the activity

Reviewers **cannot**:
- Modify the activity details, sessions, or rules.
- Publish or cancel the activity.
- Modify the reviewer allowlist (only Presidents and Admins can do this).

---

## 1. Manage Activity Reviewers (Presidents/Admins)

Presidents and Admins can update the list of allowed reviewer emails without modifying the rest of the activity configuration. This action immediately invalidates any cache and instantly grants or revokes access to the assigned users.

**URL**: `PATCH /api/activities/{activity_id}/reviewers`  
**Method**: `PATCH`  
**Auth Required**: President or Admin (Activity Owner) 🔐

### Path Parameters
- `activity_id` (integer): ID of the activity

### Request Body
The body requires an `emails` array. Sending an empty array `[]` will remove all reviewers.

```json
{
  "emails": [
    "trainer.jane@university.edu",
    "external.instructor@company.com"
  ]
}
```

### Response: `200 OK`
Returns the updated activity resource. The array will be available in the `reviewer_emails` field.

```json
{
  "id": 42,
  "title": "Advanced Leadership Workshop",
  "reviewer_emails": [
    "trainer.jane@university.edu",
    "external.instructor@company.com"
  ],
  ...
}
```

### Error Responses
- **403 Forbidden**: If the user is not the President of the organization managing this activity.
- **404 Not Found**: If the activity does not exist.

---

## 2. Reviewer Registration Workflow (Frontend Integration)

When a Trainer or Instructor needs to evaluate students, the flow is:

1. **President configures the activity:**
   - President navigates to the activity management page in the UI.
   - Adds the Trainer's email using `PATCH /api/activities/{id}/reviewers`.
2. **Trainer logs in or signs up:**
   - The trainer logs into the student portal using their email. If they don't have an account, they can sign up. Their email must match exactly.
3. **Trainer acccesses Activity:**
   - The UI can display activities the trainer is authorized to review. (Usually they just navigate to the activity page).
   - When the trainer accesses `GET /api/activities/{activity_id}/registrations`, the backend will allow the request based on their email.
4. **Trainer reviews applications:**
   - The trainer uses the `POST /api/activities/{activity_id}/registrations/{registration_id}/review` endpoint (documented in [Application Review API](APPLICATION_REVIEW_API.md)) to approve or reject students.

### Endpoints Accessible by Reviewers

Because they acts as a "Delegated Admin" for specific tasks, a user on the `reviewer_emails` list can perform `GET`, `POST`, `PATCH`, `DELETE` operations on these specific domains for that activity:

- **Registrations:** View all applications and participants.
- **Application Review:** Approve or reject questionnaire submissions.
- **Attendance:** Open/close attendance windows, view live attendance lists, and manually mark students present or absent.

The frontend should conditionally render "Review Applications" and "Manage Attendance" buttons for users if their current email is found in the `Activity.reviewer_emails` array returned in the general Activity Details endpoint.

---

## Data Structures

### `ActivityReviewersUpdateRequest`
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| emails | array of strings | ✅ Yes | List of plain email strings. Max 50 per activity. |

### `ActivityResponse` (Partial)
Notice the new `reviewer_emails` list.
```json
{
  "id": 10,
  "title": "Summer Tech Bootcamp",
  "status": "PUBLISHED",
  "reviewer_emails": ["bootcamp_trainer@tech.edu"],
  ...
}
```