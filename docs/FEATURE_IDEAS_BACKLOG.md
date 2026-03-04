# CAMS Feature Ideas Backlog

A running list of brainstormed features for future development.  
Each idea includes a short product description, who it benefits, and the key backend engineering challenges involved.

---

## ✅ Already Implemented

### Waitlist Auto-Promotion
**Beneficiaries:** Students, Presidents  
When a registered student withdraws from a full activity, the system automatically promotes the first person on the waitlist and updates their status — all within a single database transaction to prevent race conditions.
> Notifications are out of scope for now but can be added later when a notification system is in place.

---

## 🗂️ Round 1 — Core UX Enhancements

### 1. Post-Activity Feedback & Rating System
**Beneficiaries:** Students, Presidents, Admins  
**The Idea:**  
After an activity ends, students must submit a short rating (1–5 stars) and optional text feedback before their stamp or certificate is issued. This adds a mandatory "closure" step to the participation lifecycle.

**Backend Challenges:**
- Extend the stamp/certificate issuing state machine with a new `awaiting_feedback` state.
- New `Feedback` model linked to `Registration` and `Activity`.
- Calculate rolling average ratings per activity and organization without hurting read performance (caching or incremental update strategies).
- Admin endpoints to aggregate ratings across organizations and semesters.

---

### 2. Calendar Integration Feeds (`.ics`)
**Beneficiaries:** Students  
**The Idea:**  
Each student gets a personalized, subscribable calendar URL (`.ics` format) that automatically syncs their registered CAMS activities to Google Calendar, Apple Calendar, or Outlook.

**Backend Challenges:**
- New endpoint `GET /students/me/calendar.ics` returning `text/calendar` formatted response.
- Secure it with a long-lived "calendar token" passed as a query parameter (e.g., `?token=abc123`) instead of standard JWTs, since calendar clients can't pass `Authorization` headers.
- Token revocation and regeneration logic.

---

### 3. Gamification & Leaderboards
**Beneficiaries:** Students, Admins  
**The Idea:**  
A ranked dashboard showing the most active students (by stamps earned) and the best-performing organizations (by attendance rate and ratings). Admins can use this directly for scholarship evaluations.

**Backend Challenges:**
- Complex SQL aggregations (`GROUP BY`, `COUNT`, `SUM`, Window Functions).
- Materialized views or Redis caching to avoid recalculating full university rankings on every request.
- Semester-scoped leaderboards (rankings reset per semester, historical data preserved).
- Pagination and score breakdown endpoints.

---

### 4. Targeted Announcement System
**Beneficiaries:** Presidents, Students  
**The Idea:**  
Presidents can broadcast messages (schedule changes, venue updates, what to bring) exclusively to students who are `registered` for a specific activity or activity day. Students see these in a personal "Inbox" or "Updates" feed.

**Backend Challenges:**
- New `Announcement` model linked to `Activity` or `ActivityDay`.
- New `AnnouncementRead` mapping table to track read/unread state per student (enabling "New!" badge logic).
- `GET /me/announcements` endpoint that filters only announcements for activities the student is registered for — no leaking announcements across activities.
- Pagination and mark-as-read endpoints.

---

## 🎓 Round 2 — Trainer-Led Activity & Chaoxing-Inspired Features

### 5. Resource Vault (Secure File Distribution)
**Beneficiaries:** Trainers, Students  
**The Idea:**  
Trainers or organizers can upload PPTs, PDFs, or reference links to an activity. Files are strictly gated — only `registered` (or `attended`) students can access them. No more distributing materials through WhatsApp groups.

**Backend Challenges:**
- Integration with **AWS S3** (or self-hosted **MinIO**) using `boto3` — files are never stored in PostgreSQL.
- **Presigned URLs:** Generate short-lived, signed download URLs so students download directly from the storage bucket without routing the file through the FastAPI server.
- `ActivityResource` model linked to `Activity` with metadata (file name, type, upload timestamp, uploaded_by).
- Multipart form data file upload handling in FastAPI.
- Access control check at Presigned URL generation time (verify student is registered before issuing URL).

---

### 6. Activity-Gated Micro-Quizzes
**Beneficiaries:** Presidents, Trainers, Admins  
**The Idea:**  
Organizers attach a short 3–5 question quiz to an activity. A student must score above a configured threshold (e.g., ≥80%) to unlock their stamp — even if their QR attendance was already scanned. Prevents students from scanning and leaving early.

**Backend Challenges:**
- New models: `Quiz`, `Question`, `QuizOption` (with `is_correct` flag), `QuizSubmission`, `SubmissionAnswer`.
- Auto-grading service logic: scores the submission against correct options, calculates the percentage, and conditionally triggers stamp issuance — all within a single database transaction.
- Configurable `pass_threshold` per quiz (stored on the `Quiz` model).
- Preventing re-submission abuse (one submission per registration, `resubmit` only if president allows it).
- Stamp state machine updated: `Attendance Met` → `Quiz Passed` → `Stamp Issued`.

---

### 7. Flash Polls & Live Q&A Board (WebSockets)
**Beneficiaries:** Trainers, Students  
**The Idea:**  
During a live activity, the trainer can launch a time-limited "Flash Poll" (e.g., only open for 60 seconds) or host an anonymous live Q&A board where students can submit and upvote questions. Results update in real-time without page refresh.

**Backend Challenges:**
- **WebSockets** (a fundamentally different protocol from HTTP — server pushes data to clients).
- In-memory **Connection Manager** in FastAPI: holds active WebSocket connections keyed by `activity_id`, broadcasts events (poll launched, new question, vote count update) to all connected students.
- Poll lifecycle state machine: `created` → `active` (open for N seconds) → `closed` (results frozen).
- Vote de-duplication: one vote per student per poll option, enforced at the DB level with a unique constraint.
- Graceful connection handling (reconnects, dropped connections, server restarts).

---

### 8. Multi-Factor "Task" Attendance
**Beneficiaries:** Presidents, Trainers  
**The Idea:**  
An `AttendanceSession` gains a configurable `type` field. Presidents choose how strictly they want to verify presence based on the importance of the event:
- **QR Code** — Standard scan.
- **Photo Upload** — Student uploads a selfie at the venue.
- **Takeaway Writing** — Student submits a minimum N-word summary of what they learned.

**Backend Challenges:**
- `AttendanceSession.type` enum: `qr_code`, `photo_upload`, `takeaway`.
- **Strategy Pattern** in the service layer: a clean dispatcher that delegates verification to separate handler services (`QRVerificationService`, `PhotoVerificationService`, `TakeawayVerificationService`) instead of a giant `if/else` block.
- Photo upload storage via S3/MinIO (same as Resource Vault).
- President review workflow for manual types (`photo_upload`, `takeaway`) — these can't be auto-approved; they go into a `pending_review` queue.
- Word count validation for `takeaway` type at the API layer using Pydantic validators.

---

## 📌 Priority Notes

| Feature | Learns | Difficulty |
|---|---|---|
| Feedback & Ratings | State machines, aggregations | Medium |
| Calendar Feeds | HTTP content types, token auth | Easy–Medium |
| Leaderboards | Advanced SQL, Redis caching | Medium–Hard |
| Announcements | Relational feed design, read receipts | Medium |
| Resource Vault | S3/MinIO, Presigned URLs, file uploads | Medium–Hard |
| Micro-Quizzes | Deep relational modeling, transactions | Hard |
| Flash Polls & Q&A | WebSockets, real-time systems | Hard |
| Multi-Factor Attendance | Strategy pattern, review queues | Hard |
