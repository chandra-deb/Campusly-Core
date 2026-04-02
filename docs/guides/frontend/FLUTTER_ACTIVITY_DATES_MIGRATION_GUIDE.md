# Flutter Migration Guide: Dynamic Activity Dates & Proposed Location Shift

## 📌 Overview
We have refactored the Backend API to handle **Activity Dates** dynamically. 
Previously, Presidents had to hardcode `start_date` and `end_date` when creating an Activity, which often conflicted to the actual Dates/Times of the Sessions they added later. 

To prevent data anomalies, **Activity dates are now automatically calculated by the backend** based on the earliest and latest `ActivitySession` times.

---

## 🛠 API Changes

### 1. Creating an Activity (`POST /activities`)
* **Change**: `start_date` and `end_date` are now **OPTIONAL** (`null`).
* **Why**: When a President creates a Draft, no sessions exist yet. They no longer need to guess the exact dates at creation time.
* **Payload Example**:
  ```json
  {
    "org_id": 123,
    "title": "Hackathon 2026",
    // start_date and end_date can be omitted or sent as null
  }
  ```

### 2. Updating an Activity (`PATCH /activities/{id}`)
* **Change**: `start_date` and `end_date` are no longer required in the update payload.

### 3. Fetching Activities (`GET /activities`, `GET /activities/{id}`)
* **Change**: For Draft activities with **no sessions yet**, `start_date` and `end_date` will be passed down as `null`.
* **Behavior**: Once sessions are added, the backend will compute these fields and return standard ISO-8601 strings.

---

## 📱 UI Updates Required (Flutter)

1. **Activity Creation Form**: 
   - Remove the `start_date` and `end_date` date-pickers from the initial "Create Activity" screen. 
   - Let the President just fill out Title, Description, Type, etc.
   
2. **Activity Details / List Views**:
   - If `start_date` or `end_date` is `null`, display something like `"Dates TBD"` or `"No sessions scheduled"`.
   - Ensure your Dart models use `DateTime?` for both of these fields so the JSON parser doesn't crash on `null`.

---

## � API Changes: `location` Moved to Sessions

As discussed, we also moved the `location` field from the main `Activity` to the `ActivitySession`. For multi-day events, sessions often happen in different locations (e.g., Day 1 in the Auditorium, Day 2 in a Lab).

### What changed?
1. **Create Activity** (`POST /activities`): The `location` field has been removed. Do not send it.
2. **Read Activity**: The `location` field has been removed from the Activity details response.
3. **Session Management (`POST /activities/{id}/sessions` and `PATCH /activities/{id}/sessions/{session_id}`)**:
   - You can now pass an optional `location` string when creating or updating a session.
4. **Session Read**: The session objects now include a `location` field.

### UI Updates Required (Flutter)
- **Remove** the Location input from the "Create Activity" screen.
- **Add** a Location input to the "Add Session" / "Edit Session" screen.
- In your UI, if you need an overall "Activity Location", you might want to show `"Multiple Locations"` (if sessions differ) or the first session's location when displaying details.
