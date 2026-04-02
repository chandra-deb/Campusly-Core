# 🎓 Activity Registration System Architecture

## 1. Executive Summary & The Problem

In a live university environment, the registration system must handle two drastically different realities:
1. **The "Concert Ticket" Spike**: A hyper-popular campus-wide event opens, and 5,000 students try to register in the first 5 seconds. Standard relational database row-locking will bottleneck, timeout, or accidentally oversell capacity.
2. **The "Complex Application"**: A specialized volunteer event requires students to fill out long questionnaires, form teams, or await manual approval from an Organization President.

### The Two-Path Solution
CAMS solves this using a **Dual-Path Architecture**:
* **The Redis-First Atomic Path**: A pure-in-memory queue using Lua scripts for sub-millisecond capacity checks. It bypasses the database entirely during the traffic spike, ensuring we never oversell.
* **The PostgreSQL Track Path**: A traditional relational flow utilizing pessimistic locking (`SELECT FOR UPDATE`) for complex, multi-step registrations like teams, waitlists, and approval workflows.

---

## 2. Core Data Models (ERD)

At the heart of the system is the `RegistrationTrack`. Instead of configuring rules on the Activity itself, every activity has at least one Track (e.g., a "General Admission" track).

```mermaid
erDiagram
    ACTIVITY {
        int id PK
        string status
        datetime registration_open
        datetime registration_close
    }
    
    REGISTRATION_TRACK {
        int id PK
        int activity_id FK
        string name
        boolean requires_approval
        int max_participants
        boolean has_waitlist
        jsonb questionnaire_schema
        boolean team_mode_enabled
    }

    ACTIVITY_REGISTRATION {
        int id PK
        int activity_id FK
        int track_id FK
        int student_id FK
        string status "REGISTERED, PENDING_APPROVAL"
        datetime registered_at
        jsonb questionnaire_answers
    }

    REGISTRATION_WAITLIST {
        int id PK
        int activity_id FK
        int track_id FK
        int student_id FK
        string status "WAITING, PROMOTED"
        datetime joined_at
    }

    TEAM {
        int id PK
        int track_id FK
        int leader_student_id FK
        string status "FORMING, APPROVED"
    }

    ACTIVITY ||--o{ REGISTRATION_TRACK : "configures"
    REGISTRATION_TRACK ||--o{ ACTIVITY_REGISTRATION : "has"
    REGISTRATION_TRACK ||--o{ REGISTRATION_WAITLIST : "queues"
    REGISTRATION_TRACK ||--o{ TEAM : "groups"
```

---

## 3. Workflow A: The High-Concurrency Atomic Path

*Use Case: General Admission, no questionnaires, massive traffic.*

When thousands of users hit the API, the database cannot safely execute `COUNT()` and `INSERT` concurrently without locking the table and crashing. We use **Redis** and **Lua Scripting**.

1. **Memory Load**: Activity config (`max_participants`) is cached in a Redis Hash (`HGETALL`).
2. **Atomic Execution**: A Lua Script runs on Redis. Lua in Redis is single-threaded and atomic. It checks the current participant count, increments it if under capacity, and returns a ticket number.
3. **Queueing**: If successful, the API immediately responds `200 OK` to the user. Behind the scenes, the registration payload is pushed to a Redis Stream (`cams:registration:events`).
4. **Zero Database Locks**: The primary PostgreSQL DB is completely untouched by the user's synchronous request.

---

## 4. Workflow B: Track-Based & Approval Registration

*Use Case: Special roles (e.g., Volunteer, Competitor) requiring screening or custom data.*

If a track has `requires_approval = True` or limits that need careful DB checks, we fallback to PostgreSQL.

1. **Pessimistic Locking**: The API initiates a `SELECT FOR UPDATE` on the `RegistrationTrack`. This locks that specific row. Other concurrent requests for *this* track will wait, preventing race conditions.
2. **Data Validation**: The student's JSON answers are validated against the track's `questionnaire_schema`.
3. **Status Staging**: Instead of `REGISTERED`, the record is inserted as `PENDING_APPROVAL`.
4. **President Review**: The Organization President reviews the answers and transitions the status to `REGISTERED` or `REJECTED`.

---

## 5. Workflow C: Team Registration Mode

*Use Case: Hackathons, group competitions.*

If a track has `team_mode_enabled = True`, individual registrations are blocked.

1. **Formation**: A student becomes a *Leader* by creating a `Team` (`status: FORMING`).
2. **Dual Questionnaires**: 
   - Leader fills out the `team_questions_schema` (e.g., "What is your project name?").
   - Members join via an invite code and fill out the `member_questions_schema` (e.g., "What is your specific role?").
3. **Submission**: Once the team hits `team_size_min`, the leader submits the team (`status: PENDING_APPROVAL`).
4. **Approval**: If approved, *all* underlying `TeamMember` entities are granted an `ActivityRegistration`. Capacity is reduced by the total team size.

---

## 6. The Abstract JSONB Schema Engine

To avoid altering the database schema every time a President wants to ask a new question, CAMS relies on Postgres `JSONB`.

**Track Schema Setup (Defined by President):**
```json
{
  "questions": [
    {
      "id": "q1",
      "type": "single_choice",
      "required": true,
      "options": ["T-Shirt Size M", "T-Shirt Size L"]
    }
  ]
}
```

**Student Answer (Stored in ActivityRegistration):**
```json
{ "q1": "T-Shirt Size M" }
```
*Note: The service layer strictly validates the student's answer payload against the track's requirement schema before committing to the DB.*

---

## 7. Waitlist FIFO & Auto-Promotion Mechanics

When capacity is full, subsequent users are inserted into the `RegistrationWaitlist` table.

- **Strict FIFO**: Prioritization is strictly defined by the `joined_at` timestamp.
- **The Trigger**: When a registered student executes a `WITHDRAW` (or Admin cancels them), the system detects a freed capacity slot.
- **Auto-Promotion (`_promote_from_waitlist`)**: 
  1. The DB locks the track.
  2. Queries the oldest `WAITING` status user (`ORDER BY joined_at ASC LIMIT 1`).
  3. Updates their state to `PROMOTED`.
  4. Automatically generates their `ActivityRegistration` instance.
  5. *In a team context:* If teams are waitlisted, it checks if the freed capacity covers the whole team. If not, it waits.

---

## 8. Eventual Consistency: The Background Worker

For the High-Concurrency Path (Workflow A) to function, we need a way to sync Redis tickets back into PostgreSQL independently of the user's request.

We use an asynchronous Python daemon: `registration_worker.py`.

1. **Redis Streams (`XREADGROUP`)**: The worker acts as a consumer group, polling the `cams:registration:events` stream.
2. **Batch Processing**: It pulls events in batches and inserts them into PostgreSQL (`ActivityRegistration`).
3. **Heal Drift (Check-and-Mutate)**: Before inserting, the worker does a final `HGET` to ensure the student didn't cancel their ticket *after* the event was queued but *before* the worker processed it.
4. **Idempotency**: Once the Postgres `COMMIT` is successful, the worker issues an `XACK` to acknowledge the message. If the DB goes offline, the stream pauses and retries later without losing data or double-charging capacity.

---

### Mentor Note 🧠: Trade-offs to Remember
> **Why not just always use Redis?** 
> *Redis is fast but lacks relational integrity. You cannot easily do "Has this user answered all required questions and belong to a team that is approved?" in Redis. We use Redis purely for "Is there a numeric slot left?" (Spike traffic). We use Postgres for "Is this user qualified?" (Complex logic).*
