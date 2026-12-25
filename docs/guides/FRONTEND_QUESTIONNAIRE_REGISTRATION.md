# Frontend Guide: Questionnaire & Application-Based Registrations

This guide explains how to implement the frontend for our new **Dual-Path Registration System** on the `development` branch.

Activities can now either be normal "Instant Registrations" (using the existing Redis flow) or "Application-Based" (requiring students to fill out a questionnaire and wait for President approval).

---

## 1. President Flow: Creating a Questionnaire

When a President creates or edits an Activity, they can now enable an application process. To do this, send the following fields in the Activity creation/update payload:

- `requires_approval` (boolean): Set to `true`.
- `questionnaire_schema` (JSON Object): A definition of the form fields the student must fill out.

### Schema Structure & Supported Types

The backend natively enforces the types, boundaries, and required fields dynamically. The UI should render form inputs based on this array.

```json
{
  "requires_approval": true,
  "questionnaire_schema": {
    "questions": [
      {
        "id": "q_motivation",
        "type": "text",
        "label": "Why do you want to join this activity?",
        "required": true,
        "max_length": 500
      },
      {
        "id": "q_shirt_size",
        "type": "single_choice",
        "label": "What is your T-shirt size?",
        "required": true,
        "options": ["S", "M", "L", "XL"]
      },
      {
        "id": "q_skills",
        "type": "multiple_choice",
        "label": "Select your technical skills",
        "required": false,
        "options": ["Python", "Design", "Marketing", "Event Planning"]
      },
      {
        "id": "q_commit",
        "type": "boolean",
        "label": "I commit to attending all mandatory sessions.",
        "required": true
      },
      {
        "id": "q_portfolio",
        "type": "url",
        "label": "Link to your portfolio or LinkedIn (must be http/https)",
        "required": false
      },
      {
        "id": "q_age",
        "type": "number",
        "label": "What is your current age?",
        "required": true,
        "min": 17,
        "max": 30
      }
    ]
  }
}
```

*Note: The frontend form builder should allow the President to easily construct this JSON array. The `id` for each question can be randomly generated (e.g., `q_123abc`).*

---

## 2. Student Flow: Filling out the Application

When a student views an activity, the interface should check `activity.requires_approval`.

- **If `false`**: Show standard "Register Now" button (`POST /activities/{id}/register`).
- **If `true`**: Render the form from the `activity.questionnaire_schema.questions` array.

### Submitting the Application

Once the student fills out the form, submit the answers as a key-value dictionary mapping the question `id` to the student's answer.

**Endpoint**: `POST /activities/{id}/register-application`

**Payload (`RegistrationApplicationRequest`)**:
```json
{
  "questionnaire_answers": {
    "q_motivation": "I am very passionate about this cause.",
    "q_shirt_size": "M",
    "q_skills": ["Python", "Design"],
    "q_commit": true,
    "q_portfolio": "https://linkedin.com/in/student",
    "q_age": 20
  }
}
```

### UI States for the Student
If the student fetches their registration status via `GET /activities/{id}/for-student`, they may now see a status in `registration_status.user_state` of:
- `PENDING_APPROVAL`: Show them a "Your application is under review by the organizers" message.
- `REJECTED`: Show "Your application was not selected."
- `REGISTERED`: If approved, they transition to normal registered status.

The `registration_status.actions` object will additionally provide booleans to direct the CTA:
- `can_apply`: Activity is open for applications and user hasn't applied.
- `can_view_application`: User has submitted an application and can view their answers/status.

### Viewing Submitted Applications
To let the student view what they submitted (or the rejection note from the president), simply call:

**Endpoint**: `GET /activities/{id}/my-application`

**Response (`MyApplicationResponse`)**:
```json
{
  "status": "REJECTED",
  "questionnaire_answers": {
    "q_motivation": "I am very passionate about this cause."
  },
  "review_note": "Unfortunately, we reached our maximum limit."
}
```

---

## 3. President Flow: Reviewing Applications

The President needs an interface to see all `PENDING_APPROVAL` registrations, read the `questionnaire_answers`, and approve or reject them.

**Endpoint**: `POST /activities/{id}/registrations/{registration_id}/review`

**Payload (`ApplicationReviewRequest`)**:
```json
{
  "is_approved": true,
  "review_note": "Great portfolio, welcome aboard!" 
}
```

- `is_approved: true` limits are enforced by the backend. It will fail if `max_participants` has already been reached.
- `review_note` is optional, but highly recommended for rejections.

### Edge Case Notes for Frontend
* Ensure URL inputs are validated on the client side (starts with `http://` or `https://`) so the backend validator doesn't bounce it.
* Multiple choice answers *must* be structured as an array `[]`, even if only 1 option is selected.
* Booleans must be strict `true` or `false` (not strings).