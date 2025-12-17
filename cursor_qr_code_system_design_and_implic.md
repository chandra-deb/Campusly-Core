# QR code system design and implications
_Exported on 12/16/2025 at 03:14:36 GMT+8 from Cursor (2.2.20)_

---

**User**

I am planning for rotating attendence qr too....can I do this in current implementation? what need to be changed? any suggestions? I want the backend to support multiple type of attendence taking ways...and all of them will be part of attendence windows and every windows can have different type of attendence check system....ex: static qr like now, rotating qr ,,,etc in future...

---

**Cursor**


Reviewing the current implementation to understand how attendance windows and QR codes work.



Checking the attendance window model and schemas:



Checking the enums file for existing attendance type definitions:



The current implementation uses a static QR token per window. There's already a learning decision document (LDR-0004) outlining a Strategy Pattern for multiple attendance types. Here's what needs to change to support rotating QR codes and multiple attendance methods:

## Current State Analysis

**Current Implementation:**
- Single static `qr_token` per `AttendanceWindow`
- Token generated once when window is created
- No rotation mechanism

**What You Need:**
- Support multiple attendance types (static QR, rotating QR, future methods)
- Each window can have a different attendance type
- Rotating QR codes that change periodically

## Required Changes

### 1. **Add AttendanceType Enum**

```python:app/models/enums.py
# ... existing code ...

class AttendanceType(str, Enum):
    """Types of attendance verification methods."""
    QR_STATIC = "QR_STATIC"                    # Current MVP: One static QR code
    QR_ROTATING = "QR_ROTATING"                # Rotating QR codes (anti-screenshot)
    QR_DYNAMIC_VERIFIER = "QR_DYNAMIC_VERIFIER"  # Volunteer-verified (future)
    MANUAL = "MANUAL"                          # Manual check-in (future)
```

### 2. **Update AttendanceWindow Model**

Add fields to support rotating QR and attendance type:

```python:app/models/attendance_window.py
# ... existing imports ...
from app.models.enums import AttendanceType

class AttendanceWindow(SQLModel, table=True):
    # ... existing fields ...
    
    # Attendance Type
    attendance_type: AttendanceType = Field(
        default=AttendanceType.QR_STATIC,
        description="Type of attendance verification method"
    )
    
    # For rotating QR codes
    current_qr_token: Optional[str] = Field(
        default=None,
        index=True,
        max_length=255,
        description="Current active QR token (for rotating QR)"
    )
    previous_qr_token: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Previous QR token (grace period for rotating QR)"
    )
    token_updated_at: Optional[datetime] = Field(
        default=None,
        description="When the QR token was last rotated"
    )
    rotation_interval_seconds: Optional[int] = Field(
        default=None,
        ge=5,
        le=300,
        description="How often to rotate QR token (for rotating QR type)"
    )
    grace_period_seconds: Optional[int] = Field(
        default=None,
        ge=0,
        le=30,
        description="Grace period to accept previous token after rotation"
    )
    
    # Keep qr_token for backward compatibility (deprecated, use current_qr_token)
    # ... existing qr_token field ...
```

### 3. **Refactor AttendanceService with Strategy Pattern**

Create strategy handlers:

```python:app/services/attendance_service.py
# ... existing code ...

class AttendanceService:
    # ... existing methods ...
    
    @staticmethod
    def get_active_qr_token(window: AttendanceWindow) -> str:
        """
        Get the active QR token for a window.
        For static QR: returns qr_token
        For rotating QR: returns current_qr_token (rotates if needed)
        """
        if window.attendance_type == AttendanceType.QR_STATIC:
            return window.qr_token
        
        elif window.attendance_type == AttendanceType.QR_ROTATING:
            # Check if rotation is needed
            now = datetime.now(timezone.utc)
            if window.token_updated_at is None:
                # First time - initialize
                return window.current_qr_token or window.qr_token
            
            time_since_update = (now - window.token_updated_at).total_seconds()
            rotation_interval = window.rotation_interval_seconds or 10
            
            if time_since_update >= rotation_interval:
                # Need to rotate
                return window.current_qr_token or window.qr_token  # Will be updated by rotate_qr_token
            else:
                return window.current_qr_token or window.qr_token
        
        else:
            # Future types
            return window.qr_token
    
    @staticmethod
    async def rotate_qr_token_if_needed(
        session: AsyncSession,
        window: AttendanceWindow
    ) -> AttendanceWindow:
        """
        Rotate QR token if needed (for rotating QR type).
        Should be called before returning QR token to president's view.
        """
        if window.attendance_type != AttendanceType.QR_ROTATING:
            return window
        
        if window.rotation_interval_seconds is None:
            return window
        
        now = datetime.now(timezone.utc)
        
        # Check if rotation is needed
        if window.token_updated_at is None:
            # Initialize rotation
            if not window.current_qr_token:
                window.current_qr_token = AttendanceService.generate_qr_token()
            window.token_updated_at = now
            session.add(window)
            await session.commit()
            await session.refresh(window)
            return window
        
        time_since_update = (now - window.token_updated_at).total_seconds()
        
        if time_since_update >= window.rotation_interval_seconds:
            # Rotate: move current to previous, generate new current
            window.previous_qr_token = window.current_qr_token
            window.current_qr_token = AttendanceService.generate_qr_token()
            window.token_updated_at = now
            
            session.add(window)
            await session.commit()
            await session.refresh(window)
        
        return window
    
    @staticmethod
    async def validate_qr_token_for_window(
        window: AttendanceWindow,
        provided_token: str
    ) -> bool:
        """
        Validate a QR token against a window based on its attendance type.
        
        Returns True if token is valid, False otherwise.
        """
        if window.attendance_type == AttendanceType.QR_STATIC:
            return window.qr_token == provided_token
        
        elif window.attendance_type == AttendanceType.QR_ROTATING:
            # Check current token
            if window.current_qr_token == provided_token:
                return True
            
            # Check previous token (grace period)
            if window.previous_qr_token == provided_token:
                if window.token_updated_at and window.grace_period_seconds:
                    now = datetime.now(timezone.utc)
                    time_since_rotation = (now - window.token_updated_at).total_seconds()
                    if time_since_rotation <= window.grace_period_seconds:
                        return True
            
            # Fallback to old qr_token for backward compatibility
            return window.qr_token == provided_token
        
        else:
            # Future types
            return False
    
    @staticmethod
    async def validate_and_record_scan(
        session: AsyncSession,
        student_id: int,
        request: QRScanRequest,
        device_info: Optional[str] = None
    ) -> AttendanceCheck:
        """
        Validate a QR scan and record attendance if valid.
        Updated to support multiple attendance types.
        """
        # Find window by QR token (check both current and previous for rotating)
        # ... existing window lookup logic ...
        
        # Use strategy-based validation
        is_valid_token = await AttendanceService.validate_qr_token_for_window(
            window=window,
            provided_token=request.qr_token
        )
        
        if not is_valid_token:
            raise NotFoundError("Invalid QR code. Please try again.")
        
        # ... rest of validation logic ...
```

### 4. **Update Schemas**

```python:app/schemas/attendance.py
# ... existing imports ...
from app.models.enums import AttendanceType

class AttendanceWindowCreateRequest(BaseModel):
    # ... existing fields ...
    
    attendance_type: AttendanceType = Field(
        default=AttendanceType.QR_STATIC,
        description="Type of attendance verification"
    )
    
    # For rotating QR
    rotation_interval_seconds: Optional[int] = Field(
        None,
        ge=5,
        le=300,
        description="QR rotation interval (required for QR_ROTATING type)"
    )
    grace_period_seconds: Optional[int] = Field(
        default=5,
        ge=0,
        le=30,
        description="Grace period for previous token (for QR_ROTATING)"
    )
    
    @model_validator(mode='after')
    def check_consistency(self) -> 'AttendanceWindowCreateRequest':
        # ... existing validation ...
        
        # Validate rotating QR requirements
        if self.attendance_type == AttendanceType.QR_ROTATING:
            if not self.rotation_interval_seconds:
                raise ValueError("rotation_interval_seconds is required for QR_ROTATING type")
        
        return self

class AttendanceWindowResponse(BaseModel):
    # ... existing fields ...
    
    attendance_type: AttendanceType
    current_qr_token: Optional[str] = None
    rotation_interval_seconds: Optional[int] = None
    grace_period_seconds: Optional[int] = None
    token_updated_at: Optional[datetime] = None
```

### 5. **Update Window Creation Logic**

```python:app/services/attendance_service.py
@staticmethod
async def create_window(...):
    # ... existing validation ...
    
    # Generate QR token based on type
    if request.attendance_type == AttendanceType.QR_STATIC:
        qr_token = AttendanceService.generate_qr_token()
        current_qr_token = None
    elif request.attendance_type == AttendanceType.QR_ROTATING:
        qr_token = AttendanceService.generate_qr_token()  # For backward compat
        current_qr_token = AttendanceService.generate_qr_token()
    else:
        qr_token = AttendanceService.generate_qr_token()
        current_qr_token = None
    
    window = AttendanceWindow(
        # ... existing fields ...
        attendance_type=request.attendance_type,
        current_qr_token=current_qr_token,
        rotation_interval_seconds=request.rotation_interval_seconds,
        grace_period_seconds=request.grace_period_seconds or 5,
        token_updated_at=datetime.now(timezone.utc) if current_qr_token else None
    )
```

### 6. **Update Endpoints to Rotate Tokens**

```python:app/api/endpoints/attendance.py
@router.get("/windows/{window_id}")
async def get_window(...):
    """
    Get window details.
    For rotating QR, this will auto-rotate if needed.
    """
    # Rotate if needed before returning
    window = await AttendanceService.rotate_qr_token_if_needed(
        session=db,
        window=window
    )
    return window
```

## Migration Strategy

1. Add new fields as nullable (backward compatible)
2. Default all existing windows to `QR_STATIC`
3. Keep `qr_token` for backward compatibility
4. Gradually migrate to new fields

## Recommendations

1. Use a background task or lazy rotation: rotate tokens when the president's view requests the QR code
2. Frontend polling: have the president's view poll every 5 seconds to get updated QR codes
3. Grace period: accept the previous token for 5-7 seconds after rotation to handle network lag
4. Database migration: create an Alembic migration to add the new columns

Should I implement these changes? I can:
1. Create the enum
2. Update the model
3. Refactor the service with the strategy pattern
4. Update schemas and endpoints
5. Create a database migration script

```python
# ... existing code ...

class AttendanceType(str, Enum):
    """Types of attendance verification methods."""
    QR_STATIC = "QR_STATIC"                    # Current MVP: One static QR code
    QR_ROTATING = "QR_ROTATING"                # Rotating QR codes (anti-screenshot)
    QR_DYNAMIC_VERIFIER = "QR_DYNAMIC_VERIFIER"  # Volunteer-verified (future)
    MANUAL = "MANUAL"                          # Manual check-in (future)
```

```python
# ... existing imports ...
from app.models.enums import AttendanceType

class AttendanceWindow(SQLModel, table=True):
    # ... existing fields ...
    
    # Attendance Type
    attendance_type: AttendanceType = Field(
        default=AttendanceType.QR_STATIC,
        description="Type of attendance verification method"
    )
    
    # For rotating QR codes
    current_qr_token: Optional[str] = Field(
        default=None,
        index=True,
        max_length=255,
        description="Current active QR token (for rotating QR)"
    )
    previous_qr_token: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Previous QR token (grace period for rotating QR)"
    )
    token_updated_at: Optional[datetime] = Field(
        default=None,
        description="When the QR token was last rotated"
    )
    rotation_interval_seconds: Optional[int] = Field(
        default=None,
        ge=5,
        le=300,
        description="How often to rotate QR token (for rotating QR type)"
    )
    grace_period_seconds: Optional[int] = Field(
        default=None,
        ge=0,
        le=30,
        description="Grace period to accept previous token after rotation"
    )
    
    # Keep qr_token for backward compatibility (deprecated, use current_qr_token)
    # ... existing qr_token field ...
```

```python
# ... existing code ...

class AttendanceService:
    # ... existing methods ...
    
    @staticmethod
    def get_active_qr_token(window: AttendanceWindow) -> str:
        """
        Get the active QR token for a window.
        For static QR: returns qr_token
        For rotating QR: returns current_qr_token (rotates if needed)
        """
        if window.attendance_type == AttendanceType.QR_STATIC:
            return window.qr_token
        
        elif window.attendance_type == AttendanceType.QR_ROTATING:
            # Check if rotation is needed
            now = datetime.now(timezone.utc)
            if window.token_updated_at is None:
                # First time - initialize
                return window.current_qr_token or window.qr_token
            
            time_since_update = (now - window.token_updated_at).total_seconds()
            rotation_interval = window.rotation_interval_seconds or 10
            
            if time_since_update >= rotation_interval:
                # Need to rotate
                return window.current_qr_token or window.qr_token  # Will be updated by rotate_qr_token
            else:
                return window.current_qr_token or window.qr_token
        
        else:
            # Future types
            return window.qr_token
    
    @staticmethod
    async def rotate_qr_token_if_needed(
        session: AsyncSession,
        window: AttendanceWindow
    ) -> AttendanceWindow:
        """
        Rotate QR token if needed (for rotating QR type).
        Should be called before returning QR token to president's view.
        """
        if window.attendance_type != AttendanceType.QR_ROTATING:
            return window
        
        if window.rotation_interval_seconds is None:
            return window
        
        now = datetime.now(timezone.utc)
        
        # Check if rotation is needed
        if window.token_updated_at is None:
            # Initialize rotation
            if not window.current_qr_token:
                window.current_qr_token = AttendanceService.generate_qr_token()
            window.token_updated_at = now
            session.add(window)
            await session.commit()
            await session.refresh(window)
            return window
        
        time_since_update = (now - window.token_updated_at).total_seconds()
        
        if time_since_update >= window.rotation_interval_seconds:
            # Rotate: move current to previous, generate new current
            window.previous_qr_token = window.current_qr_token
            window.current_qr_token = AttendanceService.generate_qr_token()
            window.token_updated_at = now
            
            session.add(window)
            await session.commit()
            await session.refresh(window)
        
        return window
    
    @staticmethod
    async def validate_qr_token_for_window(
        window: AttendanceWindow,
        provided_token: str
    ) -> bool:
        """
        Validate a QR token against a window based on its attendance type.
        
        Returns True if token is valid, False otherwise.
        """
        if window.attendance_type == AttendanceType.QR_STATIC:
            return window.qr_token == provided_token
        
        elif window.attendance_type == AttendanceType.QR_ROTATING:
            # Check current token
            if window.current_qr_token == provided_token:
                return True
            
            # Check previous token (grace period)
            if window.previous_qr_token == provided_token:
                if window.token_updated_at and window.grace_period_seconds:
                    now = datetime.now(timezone.utc)
                    time_since_rotation = (now - window.token_updated_at).total_seconds()
                    if time_since_rotation <= window.grace_period_seconds:
                        return True
            
            # Fallback to old qr_token for backward compatibility
            return window.qr_token == provided_token
        
        else:
            # Future types
            return False
    
    @staticmethod
    async def validate_and_record_scan(
        session: AsyncSession,
        student_id: int,
        request: QRScanRequest,
        device_info: Optional[str] = None
    ) -> AttendanceCheck:
        """
        Validate a QR scan and record attendance if valid.
        Updated to support multiple attendance types.
        """
        # Find window by QR token (check both current and previous for rotating)
        # ... existing window lookup logic ...
        
        # Use strategy-based validation
        is_valid_token = await AttendanceService.validate_qr_token_for_window(
            window=window,
            provided_token=request.qr_token
        )
        
        if not is_valid_token:
            raise NotFoundError("Invalid QR code. Please try again.")
        
        # ... rest of validation logic ...
```

```python
# ... existing imports ...
from app.models.enums import AttendanceType

class AttendanceWindowCreateRequest(BaseModel):
    # ... existing fields ...
    
    attendance_type: AttendanceType = Field(
        default=AttendanceType.QR_STATIC,
        description="Type of attendance verification"
    )
    
    # For rotating QR
    rotation_interval_seconds: Optional[int] = Field(
        None,
        ge=5,
        le=300,
        description="QR rotation interval (required for QR_ROTATING type)"
    )
    grace_period_seconds: Optional[int] = Field(
        default=5,
        ge=0,
        le=30,
        description="Grace period for previous token (for QR_ROTATING)"
    )
    
    @model_validator(mode='after')
    def check_consistency(self) -> 'AttendanceWindowCreateRequest':
        # ... existing validation ...
        
        # Validate rotating QR requirements
        if self.attendance_type == AttendanceType.QR_ROTATING:
            if not self.rotation_interval_seconds:
                raise ValueError("rotation_interval_seconds is required for QR_ROTATING type")
        
        return self

class AttendanceWindowResponse(BaseModel):
    # ... existing fields ...
    
    attendance_type: AttendanceType
    current_qr_token: Optional[str] = None
    rotation_interval_seconds: Optional[int] = None
    grace_period_seconds: Optional[int] = None
    token_updated_at: Optional[datetime] = None
```

```python
@staticmethod
async def create_window(...):
    # ... existing validation ...
    
    # Generate QR token based on type
    if request.attendance_type == AttendanceType.QR_STATIC:
        qr_token = AttendanceService.generate_qr_token()
        current_qr_token = None
    elif request.attendance_type == AttendanceType.QR_ROTATING:
        qr_token = AttendanceService.generate_qr_token()  # For backward compat
        current_qr_token = AttendanceService.generate_qr_token()
    else:
        qr_token = AttendanceService.generate_qr_token()
        current_qr_token = None
    
    window = AttendanceWindow(
        # ... existing fields ...
        attendance_type=request.attendance_type,
        current_qr_token=current_qr_token,
        rotation_interval_seconds=request.rotation_interval_seconds,
        grace_period_seconds=request.grace_period_seconds or 5,
        token_updated_at=datetime.now(timezone.utc) if current_qr_token else None
    )
```

```python
@router.get("/windows/{window_id}")
async def get_window(...):
    """
    Get window details.
    For rotating QR, this will auto-rotate if needed.
    """
    # Rotate if needed before returning
    window = await AttendanceService.rotate_qr_token_if_needed(
        session=db,
        window=window
    )
    return window
```

---

**User**

As of now I am not thinking about backward compatibility....
anyway, can I also do per scan use and expire token as another option? And for all the options it should be known who provided the qr codes...because on activity there will be multiple volunteer...so president can assign the tasks to volunteers if they want to go to each student one by one...or also president can present qr code on big screen....

Let's try to design the system,,, whether it is good idea or not..and other implication things, problems may encounter...Let's brainstorm....don't code...

---

**Cursor**


Exploring the current structure to understand relationships and constraints, then brainstorming the design.



Brainstorming the design. Here are the considerations:

## Design Brainstorm: Multi-Type Attendance with QR Ownership

### Core Requirements Analysis

1. Per-scan expire tokens (one-time use)
2. Track who generated/provided the QR code
3. Support multiple volunteers with different QR codes
4. Support president displaying on big screen
5. Each window can have different attendance types

---

## Design Option 1: QR Code as Separate Entity (Recommended)

### Concept
Separate QR codes from windows. A window can have multiple QR codes, each with its own lifecycle and ownership.

### Data Model

```
AttendanceWindow (unchanged mostly)
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── Multiple QRCode instances can belong to one window

QRCode (NEW TABLE)
├── id
├── window_id (FK)
├── token (unique)
├── generated_by_user_id (FK to users) - who created it
├── generated_by_student_id (FK to students, nullable) - if volunteer is a student
├── is_active
├── is_expired
├── expires_after_scan (boolean) - for one-time use
├── scan_count (int) - how many times used
├── max_scans (int, nullable) - max uses before expiry
├── created_at
├── expires_at (nullable)
└── last_rotated_at (for rotating QR)

AttendanceCheck
├── window_id (FK)
├── qr_code_id (FK) - NEW: which specific QR code was scanned
├── student_id (FK)
├── verified_by_user_id (FK, nullable) - who verified (for volunteer mode)
└── scanned_at
```

### Pros
- Flexible: multiple QR codes per window
- Clear ownership tracking
- Supports one-time use, rotating, static, and volunteer modes
- Easy to query "which volunteer generated which QR"
- Can expire individual QR codes independently

### Cons
- More complex data model
- Need to handle multiple active QR codes per window
- Validation logic needs to check QR code state, not just window state

---

## Design Option 2: QR Code Embedded in Window (Simpler)

### Concept
Keep QR codes in the window, but add ownership and expiration fields.

### Data Model

```
AttendanceWindow
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── qr_token (current active token)
├── previous_qr_token (for rotating)
├── generated_by_user_id (FK) - who created this window's QR
├── generated_by_student_id (FK, nullable) - if volunteer
├── is_one_time_use (boolean)
├── scan_count (int)
├── max_scans (int, nullable)
└── token_updated_at

AttendanceCheck
├── window_id
├── student_id
├── verified_by_user_id (FK, nullable) - who verified
└── scanned_at
```

### Pros
- Simpler model
- One QR per window (easier to reason about)
- Less database queries

### Cons
- Can't have multiple volunteers with different QR codes for the same window
- Less flexible for "volunteer goes student-by-student" scenario
- Harder to track "which volunteer's QR was scanned"

---

## Design Option 3: Hybrid - Window + QR Instances

### Concept
Window defines the attendance method, but QR codes are separate instances that can be generated on-demand.

### Data Model

```
AttendanceWindow
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── default_qr_token (for static/big screen)
└── allows_multiple_qr_codes (boolean) - can volunteers generate their own?

QRCodeInstance (NEW TABLE)
├── id
├── window_id (FK)
├── token (unique)
├── generated_by_user_id (FK)
├── generated_by_student_id (FK, nullable)
├── is_one_time_use (boolean)
├── scan_count
├── max_scans
├── is_active
├── created_at
└── expires_at

AttendanceCheck
├── window_id
├── qr_code_instance_id (FK, nullable) - which QR was scanned
├── student_id
├── verified_by_user_id (FK, nullable)
└── scanned_at
```

### Pros
- Best of both worlds
- President can use default QR for big screen
- Volunteers can generate their own QR instances
- Clear separation of concerns

### Cons
- Most complex
- Need to handle "which QR to use" logic

---

## Recommended Approach: Option 1 (QR Code as Separate Entity)

### Rationale
- Supports all scenarios
- Clear ownership and audit trail
- Scales to future methods
- Allows multiple active QR codes per window

---

## Key Design Decisions & Implications

### 1. Who Can Generate QR Codes?

**Option A: Only President**
- Pros: Centralized control
- Cons: Volunteers can't generate their own

**Option B: President + Volunteers (assigned by president)**
- Pros: Flexible, supports volunteer workflow
- Cons: Need volunteer assignment system

**Option C: President + Any Student with OrganizationRole**
- Pros: Simple, uses existing role system
- Cons: Might be too permissive

**Recommendation: Option B** - President assigns volunteers to windows/sessions, then volunteers can generate QR codes.

---

### 2. One-Time Use Token Behavior

**Scenario:** Student scans QR → token expires immediately

**Questions:**
- What if scan fails (network error)? Should token remain valid?
- What if student scans twice quickly? (duplicate prevention already exists)
- Should expired tokens be deleted or marked expired?

**Design:**
```
QRCode
├── expires_after_scan: true
├── scan_count: 0
├── max_scans: 1
├── is_expired: false

On scan:
1. Check if expired → reject
2. Record AttendanceCheck
3. Increment scan_count
4. If scan_count >= max_scans → set is_expired = true
```

**Edge Cases:**
- Network failure after validation but before commit → token might be marked expired even though scan failed
- Solution: Use database transaction + check is_expired AFTER successful commit

---

### 3. Volunteer Assignment Model

**Question:** How do volunteers get assigned to windows?

**Option A: Assign volunteers to Activity/Session**
```
SessionVolunteer (NEW)
├── session_id
├── student_id (volunteer)
├── assigned_by_user_id (president/admin)
└── assigned_at
```

**Option B: Assign volunteers to Window**
```
WindowVolunteer (NEW)
├── window_id
├── student_id
├── assigned_by_user_id
└── assigned_at
```

**Option C: Volunteers generate QR codes on-demand (no pre-assignment)**
- Volunteer logs in, selects window, generates QR
- System tracks who generated what

**Recommendation: Option C** - Simpler, more flexible. President can still assign tasks, but volunteers self-select windows.

---

### 4. Multiple QR Codes Per Window - Conflict Resolution

**Scenario:** Window has 3 active QR codes:
- President's QR (big screen, static)
- Volunteer A's QR (one-time use, going student-by-student)
- Volunteer B's QR (one-time use, different area)

**Question:** Can all 3 be active simultaneously?

**Answer: Yes** - Different QR codes for different purposes. Validation:
1. Find QR code by token
2. Check if QR code belongs to window
3. Check if QR code is active/not expired
4. Check window is active
5. Check student registration
6. Record attendance with qr_code_id

---

### 5. Rotating QR + Ownership

**Question:** If QR rotates, who "owns" the rotated token?

**Answer:** The original generator. Rotation is automatic, but ownership stays with the creator.

```
QRCode
├── generated_by_user_id: "president_user_123"
├── token: "abc123" (rotates every 10s)
├── token_updated_at: tracks rotation
└── Ownership: Always president_user_123
```

---

### 6. Big Screen vs Volunteer QR - Same Window?

**Scenario:** President displays QR on big screen (static/rotating) while volunteers also have their own QR codes.

**Design:** Yes, supported. Window can have:
- 1 "default" QR (big screen) - generated by president
- N "volunteer" QR codes - generated by volunteers

**How to distinguish:**
```
QRCode
├── qr_purpose: "BIG_SCREEN" | "VOLUNTEER" | "GENERAL"
└── generated_by_user_id: tracks who
```

Or simpler: Check `generated_by_user_id` - if it's president, it's likely big screen.

---

## Potential Problems & Solutions

### Problem 1: Token Collision
**Issue:** Two volunteers generate QR codes simultaneously → same token?

**Solution:**
- Use UUID v4 or cryptographically secure tokens
- Database unique constraint on `token`
- Retry on collision (very rare)

---

### Problem 2: Expired Token Cleanup
**Issue:** One-time use tokens accumulate in database

**Solution:**
- Background job to delete expired tokens after 30 days
- Or archive to separate table
- Or just mark as expired (soft delete)

---

### Problem 3: Volunteer Permissions
**Issue:** Who can generate QR codes? Any student? Only assigned volunteers?

**Solution:**
- Check OrganizationRole: Must be MEMBER, VICE_PRESIDENT, or PRESIDENT of the organization
- Or create WindowVolunteerAssignment table
- Or allow any student in the organization (simplest for MVP)

---

### Problem 4: QR Code Lifecycle Management
**Issue:** When do QR codes expire? Time-based? Scan-based? Both?

**Solution:**
```
QRCode
├── expires_after_scan: boolean
├── expires_at: datetime (nullable)
├── max_scans: int (nullable)
├── scan_count: int
└── is_active: boolean

Expiry logic:
- If expires_after_scan AND scan_count >= max_scans → expired
- If expires_at AND now > expires_at → expired
- If not is_active → expired
```

---

### Problem 5: Frontend Complexity
**Issue:** President's view needs to show "default QR" while volunteers see "my QR codes"

**Solution:**
- Endpoint: `GET /windows/{window_id}/qr-codes` - returns all active QR codes
- Filter by `generated_by_user_id` for volunteer view
- President sees all, volunteers see only their own

---

### Problem 6: Audit Trail
**Issue:** Need to know "which volunteer verified which student"

**Solution:**
```
AttendanceCheck
├── qr_code_id (FK) → QRCode → generated_by_user_id
└── verified_by_user_id (nullable, for manual verification)

For QR scans: verified_by_user_id = QRCode.generated_by_user_id
For manual: verified_by_user_id = person who manually marked attendance
```

---

## Recommended Final Design

### Core Entities

1. **AttendanceWindow** - Defines the attendance window (time, session, type)
2. **QRCode** - Separate entity for QR codes with ownership
3. **AttendanceCheck** - Links student, window, and QR code

### Key Fields

**QRCode:**
- `window_id` (FK)
- `token` (unique)
- `generated_by_user_id` (FK to users)
- `generated_by_student_id` (FK to students, nullable)
- `attendance_type` (inherited from window or override?)
- `is_one_time_use` (boolean)
- `max_scans` (int, default 1 for one-time)
- `scan_count` (int)
- `is_active` (boolean)
- `is_expired` (boolean)
- `created_at`, `expires_at`

**AttendanceCheck:**
- `window_id` (FK)
- `qr_code_id` (FK, nullable for backward compat)
- `student_id` (FK)
- `verified_by_user_id` (FK, from QRCode.generated_by_user_id)
- `scanned_at`

### Attendance Types

1. **QR_STATIC** - One QR code, doesn't change, multiple scans allowed
2. **QR_ROTATING** - QR code rotates every N seconds, multiple scans allowed
3. **QR_ONE_TIME** - Each QR code can only be used once
4. **QR_VOLUNTEER** - Volunteers generate their own QR codes (can be one-time or static)

---

## Questions for You

1. Should volunteers be pre-assigned to windows, or can any organization member generate QR codes?
2. For one-time use: if a scan fails (network error), should the token remain valid for retry?
3. Can a window have both a "big screen QR" (president) and volunteer QR codes active simultaneously?
4. Should rotating QR codes be per-window (all QR codes rotate together) or per-QR-code (each QR rotates independently)?
5. Do you want to track "who verified" separately from "who generated QR"? (For manual verification scenarios)

Share your preferences and I can refine the design.

```plaintext
AttendanceWindow (unchanged mostly)
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── Multiple QRCode instances can belong to one window

QRCode (NEW TABLE)
├── id
├── window_id (FK)
├── token (unique)
├── generated_by_user_id (FK to users) - who created it
├── generated_by_student_id (FK to students, nullable) - if volunteer is a student
├── is_active
├── is_expired
├── expires_after_scan (boolean) - for one-time use
├── scan_count (int) - how many times used
├── max_scans (int, nullable) - max uses before expiry
├── created_at
├── expires_at (nullable)
└── last_rotated_at (for rotating QR)

AttendanceCheck
├── window_id (FK)
├── qr_code_id (FK) - NEW: which specific QR code was scanned
├── student_id (FK)
├── verified_by_user_id (FK, nullable) - who verified (for volunteer mode)
└── scanned_at
```

```plaintext
AttendanceWindow
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── qr_token (current active token)
├── previous_qr_token (for rotating)
├── generated_by_user_id (FK) - who created this window's QR
├── generated_by_student_id (FK, nullable) - if volunteer
├── is_one_time_use (boolean)
├── scan_count (int)
├── max_scans (int, nullable)
└── token_updated_at

AttendanceCheck
├── window_id
├── student_id
├── verified_by_user_id (FK, nullable) - who verified
└── scanned_at
```

```plaintext
AttendanceWindow
├── attendance_type: QR_STATIC | QR_ROTATING | QR_ONE_TIME | QR_VOLUNTEER
├── default_qr_token (for static/big screen)
└── allows_multiple_qr_codes (boolean) - can volunteers generate their own?

QRCodeInstance (NEW TABLE)
├── id
├── window_id (FK)
├── token (unique)
├── generated_by_user_id (FK)
├── generated_by_student_id (FK, nullable)
├── is_one_time_use (boolean)
├── scan_count
├── max_scans
├── is_active
├── created_at
└── expires_at

AttendanceCheck
├── window_id
├── qr_code_instance_id (FK, nullable) - which QR was scanned
├── student_id
├── verified_by_user_id (FK, nullable)
└── scanned_at
```

```plaintext
QRCode
├── expires_after_scan: true
├── scan_count: 0
├── max_scans: 1
├── is_expired: false

On scan:
1. Check if expired → reject
2. Record AttendanceCheck
3. Increment scan_count
4. If scan_count >= max_scans → set is_expired = true
```

```plaintext
SessionVolunteer (NEW)
├── session_id
├── student_id (volunteer)
├── assigned_by_user_id (president/admin)
└── assigned_at
```

```plaintext
WindowVolunteer (NEW)
├── window_id
├── student_id
├── assigned_by_user_id
└── assigned_at
```

```plaintext
QRCode
├── generated_by_user_id: "president_user_123"
├── token: "abc123" (rotates every 10s)
├── token_updated_at: tracks rotation
└── Ownership: Always president_user_123
```

```plaintext
QRCode
├── qr_purpose: "BIG_SCREEN" | "VOLUNTEER" | "GENERAL"
└── generated_by_user_id: tracks who
```

```plaintext
QRCode
├── expires_after_scan: boolean
├── expires_at: datetime (nullable)
├── max_scans: int (nullable)
├── scan_count: int
└── is_active: boolean

Expiry logic:
- If expires_after_scan AND scan_count >= max_scans → expired
- If expires_at AND now > expires_at → expired
- If not is_active → expired
```

```plaintext
AttendanceCheck
├── qr_code_id (FK) → QRCode → generated_by_user_id
└── verified_by_user_id (nullable, for manual verification)

For QR scans: verified_by_user_id = QRCode.generated_by_user_id
For manual: verified_by_user_id = person who manually marked attendance
```

