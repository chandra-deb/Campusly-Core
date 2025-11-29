chandra-deb: I think I found a pattern...when we just need something to do some other jobs then we use dependencies, otherwise we can use the services directly in the endpints?

GitHub Copilot: Read [](file:///home/chandra/Documents/CAMS/app/api/endpoints/auth.py)

You are spot on! That is exactly the right way to think about it. You have intuitively grasped the **Separation of Concerns** in FastAPI.

Here is the "Senior Engineer" breakdown of that pattern:

### 1. Dependencies (`Depends`) = "The Setup & The Guard"
Dependencies are for things that must happen **before** your main logic runs. They answer questions like:
*   *"Who is calling this?"* (Authentication)
*   *"Are they allowed to be here?"* (Authorization)
*   *"Do I have the tools I need?"* (Database Session)

If a dependency fails (e.g., invalid token), the endpoint code **never even executes**.

### 2. Services = "The Business Logic"
Services are for the **actual work**. They answer the question:
*   *"What is this user trying to do?"* (Register, Create Activity, Assign President)

They contain the complex rules, database queries, and calculations.

---

### A Real Example from your auth.py

Look at how clean your `register` endpoint is because of this pattern:

```python
@router.post("/register")
async def register(
    # DEPENDENCY: "Give me a database tool" (Setup)
    session: Annotated[AsyncSession, Depends(get_session)], 
    
    # Pydantic handles the "Validate the input" part automatically
    registration_data: RegisterRequest, 
):
    # SERVICE: "Do the actual work" (Business Logic)
    await register_student(registration_data, session)
    
    return MessageResponse(message="Registration successful!")
```

### The "Rule of Thumb"

| Feature | Where does it go? | Why? |
| :--- | :--- | :--- |
| **"I need the current user"** | **Dependency** | Because you need to know *who* it is before you do anything. |
| **"I need to check if they are an Admin"** | **Dependency** | Because if they aren't, you want to block them immediately. |
| **"I need a DB session"** | **Dependency** | Because it's a shared resource setup. |
| **"I need to calculate GPA"** | **Service** | This is specific business logic. |
| **"I need to create a new Organization"** | **Service** | This involves DB writes and specific rules. |

**In short:**
*   **Dependencies** prepare the stage.
*   **Services** perform the play.

chandra-deb: can you create schemas for this two functions so that I can use that schema in the route dependencies?

GitHub Copilot: Read [](file:///home/chandra/Documents/CAMS/app/schemas/organization.py)

Read [](file:///home/chandra/Documents/CAMS/app/schemas/user.py)

Read [](file:///home/chandra/Documents/CAMS/app/models/organization_role.py)

Using "Replace String in File"


```

```
Here are the schemas you need. I've added them to organization.py.

I added `AssignPresidentRequest` for the input and `OrganizationRoleResponse` for the output of the assignment.

### 1. The Schemas (organization.py)

```python
from typing import Optional
from pydantic import BaseModel, Field
from app.models.enums import OrgRole

# ... existing OrganizationCreate ...

class AssignPresidentRequest(BaseModel):
    student_user_id: str = Field(..., description="UUID of the student user to assign as president")

class OrganizationRoleResponse(BaseModel):
    id: int
    student_id: int
    org_id: int
    role: OrgRole
    is_active: bool
    
    class Config:
        from_attributes = True
```

### 2. How to use them in your Route (`app/api/endpoints/admin.py`)

Now you can use these schemas in your route dependencies to keep your controller clean.

```python
@router.post("/organizations", response_model=OrganizationResponse)
async def create_new_org(
    # 1. Schema validates the body automatically
    org_data: OrganizationCreate, 
    # 2. Dependency gets the DB session
    session: Annotated[AsyncSession, Depends(get_session)],
    # 3. Dependency checks if user is Admin
    current_user: Annotated[User, Depends(require_admin)]
):
    return await admin_service.create_organization(
        session=session, 
        org_data=org_data, 
        admin_id=current_user.id
    )

@router.post("/organizations/{org_id}/president", response_model=OrganizationRoleResponse)
async def assign_org_president(
    org_id: int,
    # 1. Schema validates the body (we just need the user_id)
    assignment_data: AssignPresidentRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_admin)]
):
    return await admin_service.assign_president(
        session=session,
        org_id=org_id,
        student_user_id=assignment_data.student_user_id,
        admin_id=current_user.id
    )
```

Made changes.

chandra-deb: can you please do it for me? create a new set of routes with prefix 'admin'

GitHub Copilot: Read [](file:///home/chandra/Documents/CAMS/app/api/routes.py)

Created [](file:///home/chandra/Documents/CAMS/app/api/endpoints/admin.py)

Using "Replace String in File"


```

```
I've created the new admin routes for you.

### 1. Created admin.py
This file contains the two endpoints we discussed, using the schemas and services. I've applied the `require_admin` dependency to ensure security.

```python
# ... imports ...

router = APIRouter()

@router.post("/organizations", ...)
async def create_new_org(...):
    # ... implementation ...

@router.post("/organizations/{org_id}/president", ...)
async def assign_org_president(...):
    # ... implementation ...
```

### 2. Updated routes.py
I've registered the new router with the `/admin` prefix.

```python
from app.api.endpoints import auth, admin

# ...

api_router.include_router(auth.router)
api_router.include_router(admin.router, prefix="/admin", tags=["Admin"])
```

Now you have:
*   `POST /api/v1/admin/organizations` - To create an org
*   `POST /api/v1/admin/organizations/{id}/president` - To assign a president

You can test these in the Swagger UI (docs). Remember you'll need to be logged in as an Admin user first

Made changes.

chandra-deb: I have just created this file.....can you help me plan all the features here?

GitHub Copilot: Research models and existing services to plan student_service.py

Read [](file:///home/chandra/Documents/CAMS/app/models/activity.py)

Read [](file:///home/chandra/Documents/CAMS/app/models/activity_registration.py)

Read [](file:///home/chandra/Documents/CAMS/app/models/student.py)

Read [](file:///home/chandra/Documents/CAMS/app/services)

Read [](file:///home/chandra/Documents/CAMS/app/services/student_service.py)

Read [](file:///home/chandra/Documents/CAMS/app/models/registration_waitlist.py)

## Plan: Student Service Features

We will implement the core business logic for students, focusing on profile management and activity registration.

### Steps
1. **Profile Management**
   - Implement `get_student_profile(user_id)` to fetch detailed student info.
   - Implement `update_student_profile(user_id, data)` for editable fields (e.g., phone).

2. **Activity Discovery**
   - Implement `get_available_activities(student_id)` to list open, published activities the student hasn't joined.

3. **Registration Logic**
   - Implement `register_for_activity(student_id, activity_id)` handling:
     - Validations (Status, Deadlines, Conflicts).
     - Capacity checks (Spot available vs. Waitlist).
     - Creating `ActivityRegistration` records.

4. **Withdrawal Logic**
   - Implement `withdraw_from_activity(student_id, activity_id)` to cancel registration.

5. **History & Status**
   - Implement `get_student_registrations(student_id)` to view past and upcoming enrollments.

### Further Considerations
1. **Concurrency:** We must use database transactions for registration to prevent overbooking (race conditions).
2. **Waitlist:** Should we auto-add to waitlist if full, or ask for confirmation first? (Plan assumes auto-logic for now).
3. **Activity Service:** General "List All Activities" (for browsing before login) belongs in a future `ActivityService`.

How does this scope look to you?

chandra-deb: Is it a good idea to auto create group for each activity where registered student will be and delete the group after the activity ends?

GitHub Copilot: Read [](file:///home/chandra/Documents/CAMS/app/models)

Read [](file:///home/chandra/Documents/CAMS/app/models/enums.py)

This is a classic system design question! As your mentor, I need to ask: **What is the purpose of this "Group"?**

Your answer depends entirely on *why* you need it.

### 1. If you mean a "Database Group" (to track who is in the activity)
**Verdict: ❌ Bad Idea (Redundant)**

You **already have this group**. It is defined by your `ActivityRegistration` table.
*   Any student with `activity_id=X` and `status='CONFIRMED'` **IS** the group.
*   Creating a separate `Group` table creates a **Single Source of Truth** problem.
    *   *Example:* If a student withdraws, you have to remember to delete them from the `Registration` table AND the `Group` table. If you forget one, your data is corrupted.

**Better Approach:** Just query the registrations.
```python
# The "Group" is just a query
async def get_activity_participants(activity_id: int, session: AsyncSession):
    statement = select(Student).join(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity_id,
        ActivityRegistration.status == RegistrationStatus.CONFIRMED
    )
    return await session.exec(statement)
```

---

### 2. If you mean a "Chat/Communication Group" (e.g., WhatsApp, Discord, or Internal Chat)
**Verdict: ⚠️ Risky (Scope Creep)**

It sounds cool, but "auto-creating and auto-deleting" chat groups is very hard to get right in a project of this size.
*   **Internal Chat:** You'd need WebSockets, message history, and read receipts. That's a whole separate project.
*   **External (WhatsApp/Telegram):** Their APIs for creating groups programmatically are often restricted, paid, or complex to manage (privacy issues with phone numbers).

**Better Approach: "Announcements" System**
Instead of a 2-way chat, build a **1-way Announcement channel**.
1.  President posts an `Announcement` linked to the `Activity`.
2.  All students with `CONFIRMED` registration get a notification (or see it on their dashboard).
3.  No need to "create" or "delete" a group. When the activity ends, you just stop posting.

### Summary Recommendation
*   **Keep it simple.**
*   Don't create a temporary "Group" entity in the database.
*   If you need to message them, query the `ActivityRegistration` table and send an email/notification to that list.

chandra-deb: Better Approach: "Announcements" System
Instead of a 2-way chat, build a 1-way Announcement channel.

President posts an Announcement linked to the Activity.
All students with CONFIRMED registration get a notification (or see it on their dashboard).
No need to "create" or "delete" a group. When the activity ends, you just stop posting.


let's talk about this in detail...

GitHub Copilot: This is a great choice. It keeps your system clean while solving the core problem: **"How do I tell participants something changed?"** (e.g., "Rain delay", "Room change", "Bring your laptop").

Here is the detailed design for the **Activity Announcement System**.

### 1. The Database Model (`Announcement`)

We need a new table to store these messages. It links directly to an `Activity`.

```python
# app/models/announcement.py (New File)
from datetime import datetime
from sqlmodel import SQLModel, Field, Relationship
from app.models.user import User
from app.models.activity import Activity

class Announcement(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    
    # Link to the Activity
    activity_id: int = Field(foreign_key="activity.id", index=True)
    
    # Content
    title: str = Field(max_length=100)
    content: str = Field(max_length=1000) # Keep it reasonably short
    
    # Metadata
    created_at: datetime = Field(default_factory=datetime.utcnow)
    created_by: str = Field(foreign_key="user.id") # The President/Admin who posted it
    
    # Relationships (Optional but helpful)
    # activity: Activity = Relationship(back_populates="announcements")
    # author: User = Relationship()
```

### 2. The "Feed" Logic (The Smart Part)

This is where the magic happens. You don't need to "send" the message to 500 students. You just **pull** the relevant messages when the student loads their dashboard.

**The Query Logic:**
*"Show me all announcements for activities where I have a CONFIRMED registration."*

```sql
-- Conceptual SQL
SELECT * FROM announcement
JOIN activity ON announcement.activity_id = activity.id
JOIN activity_registration ON activity.id = activity_registration.activity_id
WHERE 
    activity_registration.student_id = :current_student_id
    AND activity_registration.status = 'CONFIRMED'
ORDER BY announcement.created_at DESC;
```

### 3. API Endpoints Design

You will need two sides to this:

#### **A. President Side (The Publisher)**
*   `POST /activities/{activity_id}/announcements`
    *   **Permission:** Only the President of the Org (or Admin).
    *   **Action:** Creates the record in the DB.
    *   *(Future Upgrade)*: Triggers an email background task.

#### **B. Student Side (The Consumer)**
*   `GET /activities/{activity_id}/announcements`
    *   **Use Case:** Student clicks on a specific activity details page. They see a "News" tab.
*   `GET /student/announcements/feed`
    *   **Use Case:** The "Home" dashboard. Shows a mixed feed of updates from *all* their activities (like a social media timeline).

### 4. Why this is better than "Groups"

1.  **Zero Maintenance:** If a student withdraws, they stop seeing the announcements in their feed automatically (because the `JOIN` condition fails). You don't have to "remove" them from a group.
2.  **History:** A student who registers late can still see previous announcements (e.g., "Read the rules posted last week"). In a chat group, they often miss history.
3.  **Professionalism:** It prevents students from spamming "Good morning" or memes. It is strictly for official communication.

### 5. Implementation Plan

1.  **Create Model:** Add `app/models/announcement.py`.
2.  **Update Activity Model:** Add `announcements: list["Announcement"] = Relationship(...)` to `Activity`.
3.  **Create Service:** `AnnouncementService` with `create_announcement` and `get_student_feed`.
4.  **Create Routes:** Add the endpoints to `routes_activity.py` (or a new `routes_announcement.py`).

Shall we start by creating the Model?

chandra-deb: That's great...But I have one question is it a good idea to make student open the app to know whether there is a announcment or not? 

GitHub Copilot: **Excellent question!** This is exactly the kind of "user experience thinking" that separates good engineers from great ones.

You're right — **forcing students to manually check the app is bad UX**. They will miss important updates.

---

## The Solution: **Push Notifications**

Here's how real-world systems handle this (like Slack, Discord, or your university LMS):

### **Two-Layer Approach**

1. **The Announcement stays in the database** (as we designed).
2. **When created, trigger a notification** to all registered students.

---

## Implementation Strategy

### **Phase 1: Email Notifications (Easiest)**
When a president posts an announcement:
1. Query all students with `CONFIRMED` registration for that activity.
2. Send them an email: *"New announcement for [Activity Name]"*.
3. The email links back to the app.

**Pros:**
- Simple to implement (just SMTP or SendGrid).
- No extra infra needed.
- Students get it even if the app is closed.

**Cons:**
- Students might ignore emails.
- Not real-time.

---

### **Phase 2: In-App Notifications (Better UX)**
Add a **Notification System** inside your app:

1. **New Table:** `Notification`
   ```python
   class Notification(SQLModel, table=True):
       id: int | None = Field(default=None, primary_key=True)
       student_id: int = Field(foreign_key="student.id")
       title: str
       message: str
       link: str | None  # e.g., "/activities/123/announcements"
       is_read: bool = Field(default=False)
       created_at: datetime
   ```

2. **When Announcement is posted:**
   - Insert one `Notification` row **per registered student**.
   - Student sees a red badge (count of unread) on their dashboard.

3. **API Endpoint:**
   ```python
   @router.get("/notifications")
   async def get_my_notifications(current_user: Student):
       # Return unread notifications
   ```

**Pros:**
- Native app experience.
- Students see the count immediately when they open the app.

**Cons:**
- Requires polling or WebSockets for real-time updates.

---

### **Phase 3: Push Notifications (Mobile-Grade)**
If you later build a mobile app or want instant alerts:
- Use **Firebase Cloud Messaging (FCM)** or **OneSignal**.
- When announcement is created, send a push notification to all registered students' devices.

**Pros:**
- Real-time, even when app is closed.
- Professional UX.

**Cons:**
- Requires mobile app or browser push setup.
- More complex infra.

---

## My Recommendation for Your Project

Start with **Phase 1 (Email) + Phase 2 (In-App Badge)**.

Here's why:
1. **Email** ensures students are informed even if they don't open the app.
2. **In-App Notification Table** gives them a clean UI to track what they missed.
3. It's realistic for a university system (most LMS systems work this way).

---

### Updated Flow

```
President posts Announcement
    ↓
1. Save to `announcement` table
    ↓
2. Query all CONFIRMED students for that activity
    ↓
3. FOR EACH student:
   - Insert into `notification` table (in-app badge)
   - Send email (background task)
```

---

Want me to design the `Notification` model and the background email task logic?

chandra-deb: Actually mobile app is my first priority...I never heard of OneSignal,,,but I found this service looks great...

GitHub Copilot: **Excellent choice!** OneSignal is industry-standard and perfect for your use case. It's what many production apps use (including big names). Here's why it's great for you:

---

## Why OneSignal is Perfect for CAMS

### **1. Free Tier is Generous**
- **10,000 subscribers** free (way more than your university needs).
- Unlimited push notifications.
- No credit card required to start.

### **2. Multi-Platform Support**
- **Android** (via Firebase)
- **iOS** (via APNs)
- **Web Push** (browser notifications, even on desktop)
- All from one API.

### **3. Simple Integration**
You don't need to learn Firebase Cloud Messaging or Apple Push Notification Service separately. OneSignal wraps it all.

---

## How It Works (High-Level)

```
Mobile App (React Native/Flutter/Native)
    ↓
Registers device with OneSignal
    ↓
OneSignal gives you a "Player ID" (unique device token)
    ↓
Store Player ID in your database (linked to student_id)
    ↓
When President posts Announcement:
    ↓
Your Backend calls OneSignal API
    ↓
OneSignal delivers push notification to all registered devices
```

---

## Database Changes Needed

### **Add `device_token` to Student Model**

```python
# app/models/student.py
class Student(TimestampMixin, SQLModel, table=True):
    # ... existing fields ...
    
    # For Push Notifications
    onesignal_player_id: str | None = Field(default=None, index=True)
    push_enabled: bool = Field(default=True)  # Let them opt-out
```

**Why store it?**
- When the student logs in on their phone, the app sends the Player ID to your backend.
- You save it so you know which device to notify.

---

## Backend API Changes

### **1. Endpoint to Register Device**

```python
# app/api/endpoints/student.py
@router.post("/devices/register")
async def register_device(
    player_id: str,
    current_user: Annotated[User, Depends(require_student)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Called when student opens the app.
    Saves their OneSignal Player ID for push notifications.
    """
    student = await get_student_by_user_id(current_user.id, session)
    student.onesignal_player_id = player_id
    session.add(student)
    await session.commit()
    return {"message": "Device registered"}
```

---

### **2. Trigger Push on Announcement**

```python
# app/services/announcement_service.py
import httpx
from app.core.config import settings

async def send_push_notification(
    title: str, 
    message: str, 
    player_ids: list[str]
):
    """
    Send push notification via OneSignal API.
    """
    url = "https://onesignal.com/api/v1/notifications"
    headers = {
        "Authorization": f"Basic {settings.ONESIGNAL_REST_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "app_id": settings.ONESIGNAL_APP_ID,
        "include_player_ids": player_ids,  # List of device tokens
        "headings": {"en": title},
        "contents": {"en": message},
        "data": {"type": "announcement"}  # Custom data for deep linking
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(url, json=payload, headers=headers)
        return response.json()
```

---

### **3. Updated `create_announcement` Logic**

```python
async def create_announcement(
    activity_id: int,
    title: str,
    content: str,
    created_by: str,
    session: AsyncSession
):
    # 1. Save to database
    announcement = Announcement(
        activity_id=activity_id,
        title=title,
        content=content,
        created_by=created_by
    )
    session.add(announcement)
    await session.commit()
    
    # 2. Get all registered students with push enabled
    statement = select(Student).join(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity_id,
        ActivityRegistration.status == RegistrationStatus.CONFIRMED,
        Student.push_enabled == True,
        Student.onesignal_player_id.is_not(None)
    )
    result = await session.exec(statement)
    students = result.all()
    
    # 3. Extract Player IDs
    player_ids = [s.onesignal_player_id for s in students if s.onesignal_player_id]
    
    # 4. Send push notification
    if player_ids:
        await send_push_notification(
            title=f"📢 {title}",
            message=content[:100],  # Truncate for notification
            player_ids=player_ids
        )
    
    return announcement
```

---

## Mobile App Side (Quick Overview)

In your React Native/Flutter app:

```javascript
// Initialize OneSignal (example for React Native)
OneSignal.setAppId("YOUR_ONESIGNAL_APP_ID");

// Get the Player ID after user logs in
const deviceState = await OneSignal.getDeviceState();
const playerId = deviceState.userId;

// Send it to your backend
await fetch("/api/v1/student/devices/register", {
  method: "POST",
  body: JSON.stringify({ player_id: playerId }),
  headers: { "Authorization": `Bearer ${accessToken}` }
});
```

---

## Setup Steps (OneSignal Dashboard)

1. **Create Account:** Go to https://onesignal.com
2. **Create App:** "Add a New App" → Select platforms (Android/iOS)
3. **Get Credentials:**
   - `App ID` (public)
   - `REST API Key` (secret, keep in .env)
4. **Configure Firebase/APNs:**
   - For Android: Link your Firebase project
   - For iOS: Upload your APNs certificate

---

## Config Updates

```python
# app/core/config.py
class Settings(BaseSettings):
    # ... existing settings ...
    
    # OneSignal
    ONESIGNAL_APP_ID: str
    ONESIGNAL_REST_API_KEY: str
```

```bash
# .env
ONESIGNAL_APP_ID=your-app-id-here
ONESIGNAL_REST_API_KEY=your-rest-api-key-here
```

---

## Summary: What You Get

✅ **Real-time notifications** even when app is closed  
✅ **Works on Android + iOS** from one backend  
✅ **Free for your use case**  
✅ **Students never miss announcements**  
✅ **Professional UX** (like WhatsApp/Instagram)

Want me to implement the database changes and service logic now?

chandra-deb: so I don't need to use websocket...I will just do post request to OneSignal and it will deliver the notification?....great.....One thing, when user click on the notification it should open the correct app page....right?

GitHub Copilot: **Exactly!** You've got it. Let me clarify both points:

---

## 1. No WebSockets Needed ✅

**Correct.** You just make a simple HTTP POST request to OneSignal's API, and they handle all the hard parts:
- Maintaining persistent connections to devices
- Handling device offline/online states
- Retrying failed deliveries
- Managing APNs and Firebase connections

Your backend stays simple: **HTTP POST → Done.**

---

## 2. Deep Linking (Opening the Right Page) ✅

**Yes, absolutely.** This is called **Deep Linking**, and it's critical for good UX.

### How It Works

When you send the push notification, you include **custom data** that tells the app which screen to open:

```python
payload = {
    "app_id": settings.ONESIGNAL_APP_ID,
    "include_player_ids": player_ids,
    "headings": {"en": "📢 New Announcement"},
    "contents": {"en": "Check the latest update for Web Dev Workshop"},
    
    # 🔥 This is the magic part
    "data": {
        "type": "announcement",
        "activity_id": 123,
        "announcement_id": 456
    }
}
```

### Mobile App Side (React Native Example)

```javascript
// When user taps the notification
OneSignal.setNotificationOpenedHandler((notification) => {
  const data = notification.notification.additionalData;
  
  if (data.type === "announcement") {
    // Navigate to the activity details page
    navigation.navigate("ActivityDetails", {
      activityId: data.activity_id,
      tab: "announcements"  // Open directly to announcements tab
    });
  }
});
```

---

## Different Notification Types

You can use this pattern for various scenarios:

### **Announcement Posted**
```python
"data": {
    "type": "announcement",
    "activity_id": 123
}
```
→ Opens: **Activity Details → Announcements Tab**

---

### **Activity Starting Soon**
```python
"data": {
    "type": "activity_reminder",
    "activity_id": 123
}
```
→ Opens: **Activity Details**

---

### **Certificate Issued**
```python
"data": {
    "type": "certificate",
    "certificate_id": 789
}
```
→ Opens: **Certificate Viewer**

---

### **Waitlist Promoted**
```python
"data": {
    "type": "waitlist_promoted",
    "activity_id": 123
}
```
→ Opens: **Activity Details** (showing "You're now confirmed!")

---

## Implementation in Your Backend

Create a helper function to standardize notification types:

```python
# app/services/notification_service.py

from enum import Enum

class NotificationType(str, Enum):
    ANNOUNCEMENT = "announcement"
    ACTIVITY_REMINDER = "activity_reminder"
    CERTIFICATE_ISSUED = "certificate"
    WAITLIST_PROMOTED = "waitlist_promoted"
    REGISTRATION_CONFIRMED = "registration_confirmed"

async def send_push_notification(
    player_ids: list[str],
    title: str,
    message: str,
    notification_type: NotificationType,
    **extra_data  # activity_id, certificate_id, etc.
):
    payload = {
        "app_id": settings.ONESIGNAL_APP_ID,
        "include_player_ids": player_ids,
        "headings": {"en": title},
        "contents": {"en": message},
        "data": {
            "type": notification_type.value,
            **extra_data  # Merge in the specific IDs
        }
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://onesignal.com/api/v1/notifications",
            json=payload,
            headers={
                "Authorization": f"Basic {settings.ONESIGNAL_REST_API_KEY}",
                "Content-Type": "application/json"
            }
        )
        return response.json()
```

### Usage Example

```python
# When creating an announcement
await send_push_notification(
    player_ids=player_ids,
    title="📢 New Announcement",
    message=announcement.content[:100],
    notification_type=NotificationType.ANNOUNCEMENT,
    activity_id=activity_id,
    announcement_id=announcement.id
)
```

---

## Pro Tip: Add Images/Icons

OneSignal also supports:
- **Large images** (show a banner in the notification)
- **Action buttons** (e.g., "View" or "Dismiss")

```python
payload = {
    # ... other fields ...
    "big_picture": "https://yourcdn.com/activity-banner.jpg",  # Android
    "ios_attachments": {"id1": "https://yourcdn.com/banner.jpg"},  # iOS
    "buttons": [
        {"id": "view", "text": "View Details"},
        {"id": "dismiss", "text": "Later"}
    ]
}
```

---

**Bottom Line:**
- ✅ No WebSockets needed
- ✅ Simple HTTP POST to OneSignal
- ✅ Deep linking to specific screens via data payload
- ✅ Professional, scalable, mobile-first architecture

Want me to create the full `notification_service.py` with all notification types mapped out?