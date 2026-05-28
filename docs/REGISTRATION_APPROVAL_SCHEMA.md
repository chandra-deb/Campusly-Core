# Registration Approval Response Schema

**Endpoint:** `GET /api/activities/{activity_id}/registrations?status=PENDING_APPROVAL`

**Purpose:** Provide reviewers (presidents/heads) with a complete view of pending registrations including questionnaire schema, student responses, and approval capacity.

---

## 📋 Full Response Structure

```json
{
  "activity_id": 18,
  "activity_title": "Community Service Drive",
  "max_participants": 20,
  "has_waitlist": true,
  "waitlist_max": 10,
  
  "current_capacity": {
    "registered_count": 5,
    "withdrawn_count": 1,
    "cancelled_count": 0,
    "waitlist_count": 2,
    "total_approved": 7
  },
  
  "approval_capacity": {
    "main_list_spots_available": 15,
    "pending_approval_count": 3,
    "can_approve_main": 3,
    
    "waitlist_spots_available": 8,
    "pending_waitlist_count": 1,
    "can_approve_waitlist": 1
  },
  
  "questionnaire_schema": [
    {
      "id": 1,
      "question_text": "Why do you want to join this activity?",
      "question_type": "text",
      "required": true,
      "order": 1
    },
    {
      "id": 2,
      "question_text": "What is your experience level?",
      "question_type": "multiple_choice",
      "options": ["Beginner", "Intermediate", "Advanced"],
      "required": true,
      "order": 2
    },
    {
      "id": 3,
      "question_text": "Rate your enthusiasm (1-5)",
      "question_type": "rating",
      "min": 1,
      "max": 5,
      "required": false,
      "order": 3
    }
  ],
  
  "registrations": [
    {
      "id": 14,
      "student_id": 1,
      "student_name": "Chandra Deb",
      "student_university_id": "202353080101",
      "student_department": "CST",
      "status": "PENDING_APPROVAL",
      "registered_at": "2026-05-27T20:17:43.000563Z",
      "used_member_invite": false,
      
      "questionnaire_responses": [
        {
          "question_id": 1,
          "answer": "I'm passionate about community service and want to make a real impact."
        },
        {
          "question_id": 2,
          "answer": "Intermediate"
        },
        {
          "question_id": 3,
          "answer": 4
        }
      ]
    },
    {
      "id": 15,
      "student_id": 2,
      "student_name": "John Doe",
      "student_university_id": "202353080102",
      "student_department": "EEE",
      "status": "PENDING_APPROVAL",
      "registered_at": "2026-05-27T20:18:10.000000Z",
      "used_member_invite": false,
      
      "questionnaire_responses": [
        {
          "question_id": 1,
          "answer": "I want to gain experience and network with like-minded people."
        },
        {
          "question_id": 2,
          "answer": "Beginner"
        }
      ]
    }
  ],
  
  "waitlist_entries": [
    {
      "id": 25,
      "student_id": 5,
      "student_name": "Jane Smith",
      "student_university_id": "202353080105",
      "student_department": "CSE",
      "status": "PENDING_APPROVAL",
      "registered_at": "2026-05-27T20:20:00.000000Z",
      "position": 1,
      "joined_waitlist_at": "2026-05-27T20:20:00.000000Z",
      "used_member_invite": false,
      
      "questionnaire_responses": [
        {
          "question_id": 1,
          "answer": "Very interested!"
        },
        {
          "question_id": 2,
          "answer": "Advanced"
        },
        {
          "question_id": 3,
          "answer": 5
        }
      ]
    }
  ]
}
```

---

## 📊 Schema Details

### `approval_capacity` Object

Tells reviewers exactly what decisions they can make **right now**:

| Field | Type | Description |
|-------|------|-------------|
| `main_list_spots_available` | int | `max_participants - registered_count` (how many more can be approved to main list) |
| `pending_approval_count` | int | Count of `PENDING_APPROVAL` registrations |
| `can_approve_main` | int | `min(main_list_spots_available, pending_approval_count)` |
| `waitlist_spots_available` | int \| null | `waitlist_max - waitlist_count` (if `has_waitlist=true`, else null) |
| `pending_waitlist_count` | int | Count of `PENDING_APPROVAL` waitlist entries |
| `can_approve_waitlist` | int | `min(waitlist_spots_available, pending_waitlist_count)` |

**Example UI:**
```
Main List: Can approve 3 of 3 pending
Waitlist: Can approve 1 of 1 pending
⚠️ After approving all: 12 seats still available
```

---

### `current_capacity` Object

Shows the current state (for context):

| Field | Type | Description |
|-------|------|-------------|
| `registered_count` | int | Approved registrations |
| `withdrawn_count` | int | Withdrawn registrations |
| `cancelled_count` | int | Cancelled registrations |
| `waitlist_count` | int | Approved waitlist entries |
| `total_approved` | int | `registered_count + waitlist_count` |

---

### `questionnaire_schema` Array

**Single definition** applied to all students:

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Question ID (used in responses) |
| `question_text` | string | The actual question |
| `question_type` | enum | `text`, `multiple_choice`, `rating` |
| `options` | array[string] \| null | Only for `multiple_choice` type |
| `min`, `max` | int \| null | Only for `rating` type |
| `required` | bool | Whether answer is mandatory |
| `order` | int | Display order |

---

### `registrations[].questionnaire_responses` Array

**Minimal**, just the mapping:

| Field | Type | Description |
|-------|------|-------------|
| `question_id` | int | Reference to `questionnaire_schema[].id` |
| `answer` | string \| int \| null | The student's answer (type depends on question_type) |

**Frontend renders it like:**
```javascript
const question = questionnaire_schema.find(q => q.id === response.question_id);
console.log(question.question_text, "→", response.answer);
```

---

### `registrations` Object

Same as before, but with questionnaire responses:

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Registration ID |
| `student_id` | int | Student ID |
| `student_name` | string | Student's full name |
| `student_university_id` | string | University ID |
| `student_department` | string | Department/College |
| `status` | enum | `PENDING_APPROVAL`, `APPROVED`, `REJECTED`, etc. |
| `registered_at` | ISO8601 | When they registered |
| `used_member_invite` | bool | Whether they used a member invite link |
| `questionnaire_responses` | array | Their answers (normalized) |

---

### `waitlist_entries` Object

Similar to registrations but with waitlist-specific fields:

| Field | Type | Description |
|-------|------|-------------|
| `position` | int | Their position in waitlist (1 = first) |
| `joined_waitlist_at` | ISO8601 | When they joined waitlist |
| All other fields | — | Same as registrations |

---

## 🔄 Capacity Calculation Logic

**For `can_approve_main`:**
```
available_spots = max_participants - registered_count
pending = count(registrations where status == 'PENDING_APPROVAL')
can_approve_main = min(available_spots, pending)
```

**For `can_approve_waitlist`:**
```
if has_waitlist:
    waitlist_available = waitlist_max - waitlist_count
    pending_waitlist = count(waitlist_entries where status == 'PENDING_APPROVAL')
    can_approve_waitlist = min(waitlist_available, pending_waitlist)
else:
    can_approve_waitlist = 0
```

---

## 🎯 Key Design Principles

1. **Questionnaire schema is sent once** — not duplicated per student
2. **Responses are minimal** — just `question_id` + `answer`
3. **Frontend maps schema to responses** — reviewer UI responsibility
4. **Approval capacity is explicit** — no guessing for reviewers
5. **Separates main list from waitlist** — different approval flows
6. **Status field included** — for future filtering/sorting

---

## 📝 Notes for Implementation

- [ ] Query questionnaire schema by `activity_id`
- [ ] Build questionnaire_responses array from `RegistrationQuestionResponse` table
- [ ] Calculate approval_capacity on the fly (no DB storage)
- [ ] Filter registrations by `status=PENDING_APPROVAL` query param
- [ ] Include both main list registrations AND waitlist entries in response
- [ ] Ensure answer types match question_type (text as string, rating as int, etc.)
- [ ] Order questionnaire_schema by `order` field
- [ ] Order registrations by `registered_at` (oldest first, or let frontend sort)

