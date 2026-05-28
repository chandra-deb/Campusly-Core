# Questionnaire API for Registration

This document outlines the API endpoints added to allow students to retrieve and edit their questionnaire answers for a specific activity they have applied or registered for.

## Overview

Activity registrations that require approval typically use a dynamic questionnaire schema. The following endpoints allow the front-end to retrieve the answers the user previously submitted, and update them if necessary.

## Endpoints

### 1. Retrieve Questionnaire Answers

Allows a student to retrieve their submitted questionnaire answers for the given activity. It checks both active registrations and waitlisted applications.

**URL**: `GET /api/activities/{activity_id}/registration/questionnaire`
**Method**: `GET`
**Auth Required**: Yes (Student JWT)

#### Path Parameters
- `activity_id` (integer): the ID of the activity.

#### Responses

**200 OK**
```json
{
  "questionnaire_answers": {
    "question_1_id": "Answer text",
    "question_2_id": ["Choice A", "Choice B"]
  }
}
```

**404 Not Found**
Returns if the student hasn't registered or submitted an application for this activity.
```json
{
  "detail": "Registration not found"
}
```

---

### 2. Update Questionnaire Answers

Allows a student to update their submitted questionnaire answers for an activity. The submission is validated against the activity's `questionnaire_schema`.

**URL**: `PUT /api/activities/{activity_id}/registration/questionnaire`
**Method**: `PUT`
**Auth Required**: Yes (Student JWT)

#### Path Parameters
- `activity_id` (integer): the ID of the activity.

#### Request Body
```json
{
  "questionnaire_answers": {
    "question_1_id": "Updated answer text",
    "question_2_id": ["Choice C"]
  }
}
```

#### Responses

**200 OK**
```json
{
  "questionnaire_answers": {
    "question_1_id": "Updated answer text",
    "question_2_id": ["Choice C"]
  }
}
```

**400 Bad Request**
Returns if validation against the questionnaire schema fails, or if the activity does not require a questionnaire.
```json
{
  "detail": "Answer for question_1_id must be text."
}
```

**404 Not Found**
Returns if the student hasn't registered or submitted an application for this activity.
```json
{
  "detail": "Registration not found"
}
```

## Integration Flow (Frontend)

1. When a user opens their registration details or wishes to edit their application, call `GET /api/activities/{activity_id}/registration/questionnaire`. 
2. Populate the form UI with the `questionnaire_answers` object.
3. When the user submits changes, compile the new answers and send them in the `PUT /api/activities/{activity_id}/registration/questionnaire` payload.
4. Handle validation errors gracefully, mapping `400 Bad Request` messages to form fields when possible.