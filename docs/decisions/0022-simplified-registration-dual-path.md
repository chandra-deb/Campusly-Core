# Architecture Decision Record: Simplified Dual-Path Registration (Staging)

## Context
In the `dev` branch, we implemented a complex Multi-Track Registration system (`RegistrationTrack`) which allowed an activity to have multiple tracks (e.g., General, Volunteer, Participant), each with its own capacity, settings, and questionnaire schema. 
However, for the `staging` environment (and likely MVP), this adds unnecessary UI/UX complexity and introduces edge cases in capacity calculations and transaction deadlocks.

We need to support questionnaire-based registrations (applications requiring president approval) without losing the high-concurrency safety (Redis + Lua Atomic) of general admission registrations, while also keeping the database schema simple enough to easily migrate to multi-track in the future.

## Decision
We will **not** introduce the `RegistrationTrack` model into `staging`. Instead, we will implement a **Dual-Path Registration Strategy** on a single unified track (the Activity itself).

### 1. High-Traffic Path (General Admission)
- **Endpoint**: `POST /activities/{id}/register`
- **Use Case**: Standard registration, priority lists, highly concurrent flash signups.
- **Mechanism**: Kept exactly as is. Uses Redis + Lua streams for atomic lock and queueing. No questionnaires required.

### 2. Low-Traffic Path (Questionnaire Applications)
- **Endpoint**: `POST /activities/{id}/register-application`
- **Use Case**: Volunteer signups, competition entry forms where users must answer a JSONB questionnaire and await approval.
- **Mechanism**: Bypasses Redis completely. Uses direct Postgres synchrony with `SELECT FOR UPDATE` and inserts the registration with a `PENDING` status. 

## Schema Updates Required on `staging`

To support this without `RegistrationTrack`, we will add the necessary questionnaire fields directly to the existing models.

### `app/models/activity.py`
We need fields to define the application requirements:
```python
# Indicates if the activity requires manual approval (enables Application Path)
requires_approval: bool = Field(default=False)

# President-defined questionnaire template
# Example: {"questions": [{"id": "q1", "type": "text", "label": "Why do you want to join?"}]}
questionnaire_schema: dict = Field(
    default_factory=dict,
    sa_column=Column(JSONB, nullable=False, server_default="{}"),
)
```

### `app/models/activity_registration.py`
We need fields to store the student's submission and the approval metadata:
```python
# Questionnaire answers snapshot matching the schema
questionnaire_answers: Optional[dict] = Field(
    default=None,
    sa_column=Column(JSONB, nullable=True),
)

# Approval/review metadata
reviewed_by: Optional[str] = Field(
    default=None,
    sa_column=Column(
        String,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    ),
)
reviewed_at: Optional[datetime] = Field(
    default=None,
    sa_column=Column(DateTime(timezone=True), nullable=True),
)
review_note: Optional[str] = Field(default=None, max_length=1000)
```

### `app/models/enums.py` (`RegistrationStatus`)
We need to add a `PENDING` state (and possibly `REJECTED`) if they don't already exist in the staging branch:
```python
class RegistrationStatus(str, Enum):
    REGISTERED = "REGISTERED"
    WITHDRAWN = "WITHDRAWN"    # Voluntary exit by student
    CANCELLED = "CANCELLED"    # Forced exit by admin/president
    
    # NEW STATES FOR APPLICATIONS:
    PENDING = "PENDING"        # Submitted questionnaire, awaiting approval
    REJECTED = "REJECTED"      # President rejected the application
```

## Consequences
- **Positive**: Blazing fast MVP delivery. We avoid breaking existing atomic registration logic. Simpler UI for Presidents (they just turn on "Requires Approval" instead of managing multiple tracks).
- **Positive**: We completely decouple slow operations (JSON validation, large text writes) from our high-throughput Redis Lua scripts.
- **Neutral/Future**: Because the DB fields (`questionnaire_schema` and `questionnaire_answers`) map 1:1 with how `dev` handles tracks, a future migration simply extracts these from `activities` and `activity_registrations` into a `RegistrationTrack` relational table painlessly.