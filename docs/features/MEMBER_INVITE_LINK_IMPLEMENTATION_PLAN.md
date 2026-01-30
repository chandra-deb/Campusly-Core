# Member Invite Link Implementation Plan

## 📋 Overview

**Feature:** Secret invite link for organization members to get priority registration  
**Status:** � Implemented  
**Created:** January 31, 2026  
**Priority:** Medium  

---

## 📊 Phase Progress Tracking

| Phase | Description | Status | Completed |
|-------|-------------|--------|-----------|
| 1 | Database: Add fields to Activity model | 🟢 Complete | 2026-01-31 |
| 2 | API: President endpoints (generate/view/revoke) | 🟢 Complete | 2026-01-31 |
| 3 | API: Update registration endpoint | � Complete | 2026-01-31 |
| 4 | Schemas: Invite response schemas | 🟢 Complete | 2026-01-31 |
| 5 | Schemas: Registration schema update | 🟢 Complete | 2026-01-31 |
| 6 | Model: Track invite usage in Registration | 🟢 Complete | 2026-01-31 |
| 7 | Service: Member invite service | 🟢 Complete | 2026-01-31 |
| 8 | Service: Org membership check helper | 🟢 Complete | 2026-01-31 |
| 9 | Tests: Unit and integration tests | 🔴 Not Started | |

**Legend:** 🔴 Not Started | 🟡 In Progress | 🟢 Complete

**Overall Progress:** 8/9 phases complete (89%)

---

## 🎯 Feature Summary

Presidents can generate a secret invite link for their organization's activities. When organization members use this link to register, they receive priority placement and push non-members down in the registration queue.

### Key Behaviors

| Aspect | Behavior |
|--------|----------|
| **Who can generate?** | President of the organization |
| **Who can use?** | Any active org member (PRESIDENT, VICE_PRESIDENT, MEMBER) |
| **Priority boost** | +1000 to `priority_score` |
| **Non-members using link** | Blocked with error message |
| **Link expiry** | Never expires until registration closes |
| **Regenerate** | Invalidates previous token |

---

## 🗂️ Database Changes

### Phase 1: Add Fields to Activity Model

**File:** `app/models/activity.py`

```python
# Member invite link fields
member_invite_token: Optional[str] = Field(
    default=None,
    max_length=64,
    description="Secret token for org member priority registration"
)
member_invite_created_at: Optional[datetime] = Field(
    default=None,
    sa_column=Column(DateTime(timezone=True), nullable=True),
    description="When the invite token was generated"
)
```

**Notes:**
- No expiry field needed (expires when registration closes)
- Token is a UUID4 string (36 chars, but allow 64 for flexibility)
- `created_at` helps president know when it was generated

### Migration

```bash
alembic revision --autogenerate -m "add_member_invite_token_to_activities"
alembic upgrade head
```

---

## 📡 API Endpoints

### Phase 2: President Endpoints

#### 2.1 Generate/Regenerate Invite Link

```
POST /president/activities/{activity_id}/member-invite
```

**Request:** Empty body  
**Response:**
```json
{
    "invite_token": "abc123-uuid-here",
    "invite_url": "https://cams.app/activities/123/register?invite=abc123-uuid-here",
    "created_at": "2026-01-31T10:00:00Z",
    "message": "New invite link generated. Previous link (if any) is now invalid."
}
```

**Logic:**
1. Verify president owns this activity's organization
2. Verify activity is in `PUBLISHED` state
3. Verify registration is still open (not closed/ended)
4. Generate new UUID4 token
5. Save token + timestamp to activity
6. Return full invite URL

#### 2.2 Get Current Invite Link Info

```
GET /president/activities/{activity_id}/member-invite
```

**Response:**
```json
{
    "has_invite": true,
    "invite_token": "abc123-uuid-here",
    "invite_url": "https://cams.app/activities/123/register?invite=abc123-uuid-here",
    "created_at": "2026-01-31T10:00:00Z",
    "usage_count": 15
}
```

**Notes:**
- Returns `has_invite: false` if no token exists
- `usage_count` = count of registrations that used this token

#### 2.3 Revoke Invite Link (Optional)

```
DELETE /president/activities/{activity_id}/member-invite
```

**Response:**
```json
{
    "message": "Invite link revoked successfully"
}
```

**Logic:** Sets `member_invite_token = None`

---

### Phase 3: Student Registration Updates

#### 3.1 Modify Registration Endpoint

**Existing:** `POST /activities/{activity_id}/register`  
**Change:** Accept optional query parameter `?invite={token}`

**New Logic:**

```python
async def register_for_activity(
    activity_id: int,
    student: Student,
    invite_token: Optional[str] = None,  # NEW
    session: AsyncSession
):
    # Existing validation...
    
    # NEW: If invite token provided
    if invite_token:
        # 1. Validate token matches activity
        if activity.member_invite_token != invite_token:
            raise ValidationError("Invalid or expired invite link")
        
        # 2. Check student is org member
        is_member = await check_org_membership(
            session, 
            student_id=student.id, 
            org_id=activity.org_id
        )
        if not is_member:
            raise ValidationError(
                "This invite link is only for organization members"
            )
        
        # 3. Apply priority boost
        priority_score = calculate_priority_score(student) + 1000
        used_member_invite = True
    else:
        priority_score = calculate_priority_score(student)
        used_member_invite = False
    
    # Continue with registration...
    registration = Registration(
        ...
        priority_score=priority_score,
        used_member_invite=used_member_invite,  # NEW field
    )
```

---

## 🗂️ Schema Changes

### Phase 4: Request/Response Schemas

**File:** `app/schemas/activity.py` or new `app/schemas/member_invite.py`

```python
# Response for generating invite
class MemberInviteResponse(BaseModel):
    invite_token: str
    invite_url: str
    created_at: datetime
    message: str | None = None

# Response for getting invite info
class MemberInviteInfoResponse(BaseModel):
    has_invite: bool
    invite_token: str | None = None
    invite_url: str | None = None
    created_at: datetime | None = None
    usage_count: int = 0
```

### Phase 5: Registration Schema Updates

**File:** `app/schemas/registration.py`

Add to `Registration` response:
```python
used_member_invite: bool = False
```

---

## 🗂️ Registration Model Update

### Phase 6: Track Invite Usage

**File:** `app/models/registration.py`

```python
# Add field to track if member invite was used
used_member_invite: bool = Field(
    default=False,
    description="Whether registration used org member invite link"
)
```

**Benefits:**
- Analytics: How many used the invite vs normal registration
- President can see effectiveness of sharing the link
- Audit trail

---

## 🔧 Service Layer

### Phase 7: Member Invite Service

**File:** `app/services/member_invite_service.py`

```python
class MemberInviteService:
    
    async def generate_invite_token(
        self, session: AsyncSession, activity: Activity
    ) -> MemberInviteResponse:
        """Generate new invite token, invalidating any previous."""
        ...
    
    async def get_invite_info(
        self, session: AsyncSession, activity: Activity
    ) -> MemberInviteInfoResponse:
        """Get current invite link info with usage count."""
        ...
    
    async def revoke_invite(
        self, session: AsyncSession, activity: Activity
    ) -> None:
        """Revoke current invite link."""
        ...
    
    async def validate_invite_for_registration(
        self,
        session: AsyncSession,
        activity: Activity,
        student: Student,
        invite_token: str
    ) -> bool:
        """Validate invite token and student membership. Raises on failure."""
        ...
```

### Phase 8: Helper Function

**File:** `app/services/organization_service.py` (or similar)

```python
async def check_org_membership(
    session: AsyncSession,
    student_id: int,
    org_id: int
) -> bool:
    """Check if student has any active role in the organization."""
    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == student_id,
        OrganizationRole.org_id == org_id,
        OrganizationRole.is_active == True
    )
    result = await session.exec(statement)
    return result.first() is not None
```

---

## 📱 Frontend Considerations

### President View
- Button: "Generate Member Invite Link"
- Display current link with copy button
- Show usage count
- Option to regenerate (with warning)

### Student View
- When opening link, show: "You're registering as an organization member with priority access"
- Clear error if non-member tries to use link

---

## 🧪 Test Cases

### Unit Tests

| Test | Expected |
|------|----------|
| President generates invite | Token created, URL returned |
| President regenerates invite | Old token invalid, new token works |
| Org member uses valid invite | Registers with +1000 priority |
| Non-member uses invite | Error: "only for organization members" |
| Invalid token used | Error: "Invalid or expired invite link" |
| Invite used after registration closed | Error: "Registration is closed" |
| Get invite info with no token | Returns `has_invite: false` |
| Get usage count | Returns correct count of registrations |

### Integration Tests

| Test | Expected |
|------|----------|
| Member registers via invite, non-member registers normally | Member is ahead in queue |
| Multiple members use same invite | All get priority |
| Regenerate token, old token used | Old token rejected |

---

## 📋 Implementation Phases (Detailed)

### Phase 1: Database — Add Fields to Activity Model
**Status:** 🔴 Not Started  
**Files:** `app/models/activity.py`, migration

- [ ] Add `member_invite_token: Optional[str]` field
- [ ] Add `member_invite_created_at: Optional[datetime]` field
- [ ] Create alembic migration
- [ ] Run migration and verify

---

### Phase 2: API — President Endpoints
**Status:** 🔴 Not Started  
**Files:** `app/api/endpoints/president.py`

- [ ] `POST /president/activities/{activity_id}/member-invite` — Generate/regenerate invite
- [ ] `GET /president/activities/{activity_id}/member-invite` — Get invite info
- [ ] `DELETE /president/activities/{activity_id}/member-invite` — Revoke invite
- [ ] Add validation: activity must be published
- [ ] Add validation: registration must be open

---

### Phase 3: API — Update Registration Endpoint
**Status:** � Complete  
**Files:** `app/api/endpoints/activities.py`, `app/services/registration_service.py`

- [x] Add optional `invite` query parameter to registration endpoint
- [x] Validate invite token if provided
- [x] Check student org membership
- [x] Apply priority tracking for valid invite (`used_member_invite` flag)
- [x] Block non-members with clear error message

---

### Phase 4: Schemas — Invite Response Schemas
**Status:** 🔴 Not Started  
**Files:** `app/schemas/member_invite.py`

- [ ] Create `MemberInviteResponse` schema
- [ ] Create `MemberInviteInfoResponse` schema
- [ ] Add to `__init__.py` exports

---

### Phase 5: Schemas — Registration Schema Update
**Status:** � Complete  
**Files:** `app/schemas/registration.py`

- [x] Add `used_member_invite: bool` to registration response schema
  - Added to `RegistrationResponse` schema
  - Added to `ActivityRegistrationInfo` schema (for president analytics)

---

### Phase 6: Model — Track Invite Usage in Registration
**Status:** � Complete  
**Files:** `app/models/activity_registration.py`, migration

- [x] Add `used_member_invite: bool` field to ActivityRegistration model
- [x] Create alembic migration
- [x] Run migration and verify

---

### Phase 7: Service — Member Invite Service
**Status:** 🔴 Not Started  
**Files:** `app/services/member_invite_service.py`

- [ ] Create `MemberInviteService` class
- [ ] Implement `generate_invite_token()` method
- [ ] Implement `get_invite_info()` method
- [ ] Implement `revoke_invite()` method
- [ ] Implement `validate_invite_for_registration()` method
- [ ] Add usage count query logic

---

### Phase 8: Service — Org Membership Check Helper
**Status:** � Complete  
**Files:** `app/services/organization_service.py`

- [x] Add `check_org_membership()` helper function
- [x] Query `OrganizationRole` for active membership
- [x] Return boolean result

**Implementation Notes:**
- Created new `organization_service.py` with standalone `check_org_membership()` function
- Updated `member_invite_service.py` to use the shared helper (DRY principle)
- Function checks for any active role (PRESIDENT, VICE_PRESIDENT, or MEMBER)

---

### Phase 9: Tests
**Status:** 🔴 Not Started  
**Files:** `tests/test_member_invite.py`

- [ ] Test: President generates invite successfully
- [ ] Test: President regenerates invite (old invalidated)
- [ ] Test: Org member registers with valid invite (+1000 priority)
- [ ] Test: Non-member blocked from using invite
- [ ] Test: Invalid token rejected
- [ ] Test: Invite usage after registration closed
- [ ] Test: Get invite info with no token
- [ ] Test: Usage count accuracy
- [ ] Integration: Member vs non-member queue ordering

---

## ⚠️ Edge Cases to Handle

1. **Activity not published** → Cannot generate invite
2. **Registration closed** → Cannot use invite (but can view)
3. **Student already registered** → Normal duplicate check applies
4. **Student's org role deactivated after invite generated** → They can't use it
5. **Activity cancelled** → Invite becomes useless (activity state check)
6. **Waitlist scenario** → Priority still applies for waitlist ordering

---

## 🔗 Related Features

- **Priority Registration System** — This feature extends it
- **Organization Roles** — Used for membership validation
- **Registration System** — Modified to accept invite token

---

## 📝 Notes

- The +1000 priority boost value can be configured as a constant
- Consider adding to activity response: `has_member_invite: bool` for president UI
- Future enhancement: Multiple invite types (VIP, early bird, etc.)

---

## ✅ Definition of Done

- [ ] Database migration applied
- [ ] President can generate/view/revoke invite link
- [ ] Org members can register with priority using link
- [ ] Non-members are blocked from using link
- [ ] Usage count is tracked
- [ ] All test cases pass
- [ ] Flutter guide documented (if needed)
