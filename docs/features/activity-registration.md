# Activity Registration System

## Summary
The Activity Registration System in CAMS handles student sign-ups for campus activities. Given the scale of university-wide events, the system is designed to seamlessly manage burst traffic during registration openings, custom enrollment tracks, complex workflows involving questionnaires, dynamic capacity constraints, waitlisting with auto-promotion, and team configurations.

## Problem
In a live university environment, high-demand activities (e.g., popular workshops or campus-level tournaments) often see thousands of concurrent registration attempts within seconds. 
* **Race Conditions**: Relying solely on standard relational row locking can either bottleneck performance causing timeouts, or risk overselling capacity limit.
* **Complex Data Requirements**: Activities require diverse data from students depending on their role (e.g., participants might just need a ticket, while volunteers must answer screening questions). 
* **Waitlist Management**: Need an objective, first-come-first-served queue when caps are hit, and frictionless reallocation when users drop out to ensure maximum participation.

## Solution

To solve this, CAMS employs a dual-strategy for scaling registration:

1. **High-Concurrency Atomic Path**: Relies on Redis caching and a Lua script token bucket for lightning-fast generic registrations.
2. **Track-Based / Heavy Path**: Uses PostgreSQL pessimistic concurrency (`SELECT FOR UPDATE`) to manage specialized signups (teams, customized forms, explicit tracks).

The system delegates questionnaire configurability to **JSONB schemas**, ensuring relational constraints aren't bound by every new type of questionnaire form.

---

## Architectural Flow

### Sequence Diagram

```mermaid
sequenceDiagram
    actor Student
    participant API as Registration API
    participant Redis as Redis Cache & Lua
    participant DB as Postgres (SQLModel)
    
    rect rgba(128, 128, 128, 0.1)
        note right of Student: 1. High-Concurrency Path (No-DB Fast Path)
        Student->>API: POST /activities/{id}/register
        API->>Redis: HGETALL activity:{id}:config
        API->>Redis: Execute Lua Script (ATOMIC_REGISTRATION_SCRIPT)
        Redis-->>API: Returns Status (REGISTERED/WAITLIST) & Ticket Seq
        API-->>Student: 200 OK (Registered or Waitlisted)
        Redis->>Redis: Push to Redis Stream (Worker Sync)
    end
    
    rect rgba(0, 128, 255, 0.1)
        note right of Student: 2. Track-Based / Specific Path
        Student->>API: POST /activities/{id}/tracks/{id}/register
        API->>DB: Validate Activity & Track State
        API->>API: Validate JSON Questionnaire Answers
        alt Needs Approval?
            API->>DB: Insert ActivityRegistration (Status: PENDING_APPROVAL)
            API-->>Student: 200 Application Submitted
        else Direct Registration
            API->>DB: SELECT FOR UPDATE (Lock Track)
            API->>DB: Count existing registrations & waitlists
            alt Capacity Reached
                API->>DB: Insert RegistrationWaitlist (FIFO Joined At)
                API-->>Student: 200 Added to Waitlist
            else Capacity Available
                API->>DB: Insert ActivityRegistration (Status: REGISTERED)
                API-->>Student: 200 Successfully Registered
            end
        end
    end
    
    rect rgba(255, 128, 128, 0.1)
        note right of Student: 3. Withdrawal & Waitlist Auto-Promotion
        Student->>API: DELETE /registration
        API->>DB: Update Registration Status = WITHDRAWN
        API->>DB: Call _promote_from_waitlist()
        DB->>DB: Retrieve oldest WAITLIST entry (FIFO) limit 1
        DB->>DB: Mark Waitlist Status = PROMOTED, Set promoted_at
        DB->>DB: Insert ActivityRegistration for Promoted User
        DB-->>Redis: Sync updated status state back to Redis Hash
        API-->>Student: 200 Withdrawn
    end
```

---

## Registration Tracks & JSONB Configurations

To prevent hard-coding columns for unique event needs, Registration is divided into **Tracks** (`RegistrationTrack` model). A single activity can have multiple tracks (e.g. "General Admission", "Volunteer", "Competitor").

### JSONB Schema Engine
Instead of mapping complex relational tables for questions, the `RegistrationTrack` introduces `questionnaire_schema` natively using Postgres `JSONB`. 

**Example Schema stored in DB:**
```json
{
  "questions": [
    {
      "id": "q1",
      "type": "single_choice",
      "required": true,
      "options": ["T-Shirt Size M", "T-Shirt Size L"]
    },
    {
      "id": "q2",
      "type": "long_text",
      "required": false
    }
  ]
}
```

When a student registers, they post an `answers` JSON. The `RegistrationService._validate_questionnaire_answers` validates the structure, types, constraints, and pre-defined permutations *before* the application goes into the database.

**Student Answer Stored (`ActivityRegistration.questionnaire_answers`):**
```json
{ "q1": "T-Shirt Size M", "q2": "I love tech." }
```

### Extending to Team Configs
The JSONB schema approach elegantly scales to handling teams.
`RegistrationTrack` configures:
- `team_mode_enabled` (boolean)
- `team_size_min` / `team_size_max`
- `team_questions_schema` (JSONB - questions for the team identity)
- `member_questions_schema` (JSONB - individual questions per team member)

---

## Waitlist Queue Design

When the cap limit via the track max participants (`max_participants`) is breached, students are safely downgraded to an entry in the `RegistrationWaitlist` model.

### 1. FIFO Queue Structure
Waitlist prioritization relies completely on `joined_at` timestamps to ensure fair First-In-First-Out (FIFO) queuing. The query uses an explicit compound index `idx_waitlist_activity_joined` for high-performance ranking computations.

### 2. Auto-Promotion (`_promote_from_waitlist`)
Promotion happens dynamically during specific lifecycle events reducing active participants, such as:
- Student explicitly withdraws their registration (`WITHDRAWN`).
- Organizer cancels a student's registration (`CANCELLED`).

The system initiates an inline transaction that strictly limits to the single earliest `joined_at` record, upgrades their `WaitlistStatus` to `PROMOTED`, generates their official `ActivityRegistration` instance, and synchronizes their updated eligibility into Redis to ensure atomic tracking consistency.

If no individual waitlist entries exist but teams are on standby, the system triggers `TeamRegistrationService.promote_waitlisted_team_if_possible` to promote the next eligible unified team, scaling capacity availability iteratively.

---

## Technical Details

### Key Models

#### `ActivityRegistration`
- Represents an actual student receipt/ticket.
- **Constraints**: Uses a composite unique constraint per `activity_id` and `student_id`.
- **Fields**: Tracks `status`, `withdrawn_at`, `cancelled_at` along with reviewing logs (`reviewed_by`, `review_note`).
- **Data Access Check**: Prevents returning valid registrations once marked `WITHDRAWN` or `CANCELLED`. Re-registration strictly blocked.

#### `RegistrationTrack`
- Orchestrates individual workflow limits and features.
- Controls approval gating (`requires_approval=True`) deferring direct registration into `PENDING_APPROVAL` status. Admin/Presidents manually transition them to `REGISTERED` evaluating their `questionnaire_answers`.

#### `RegistrationWaitlist`
- Lifecycle Statuses: `WAITING` → `PROMOTED` → `CANCELLED` → `EXPIRED`.
- Does not reserve capacity counts. Completely distinct from `ActivityRegistration` logic.

### Concurrency Integrity Mechanism
The CAMS track-level signup directly intercepts race constraints natively.
```python
track_stmt = (
    select(RegistrationTrack)
    .where(RegistrationTrack.id == track.id)
    .with_for_update() # Pessimistic PostgreSQL row-lock
)
```
While Redis limits overall activity bulk flow, the `with_for_update()` lock completely seals exact capacity math for rigorous allocations inside tracks preventing over-commits entirely.

## Future Considerations
1. **Dynamic Deadlines per Track**: Enable registration deadlines natively overriding broader Activity-level open/close limits at the track level.
2. **Partial Waitlist Gaps**: If a team attempts promotion but capacity falls short (e.g. 2 spots left, team requires 3), skip-promote individual single users rather than gridblocking the waitlist pipeline.
3. **Queue TTL Policies**: Extend waitlists with manual "Respond to Join" links containing a temporary Time-to-Live (TTL). Instead of auto-promoting silently, send a webhook asking end-users to manually confirm their spot within 24 hours.