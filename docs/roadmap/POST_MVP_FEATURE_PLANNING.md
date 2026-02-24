# 🚀 Post-MVP Feature Planning — Real User Value

**Created**: February 9, 2026  
**Purpose**: Strategic roadmap of features that deliver high value to users post-MVP  
**Audience**: Product team, engineering leads, stakeholders

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Feature Categories](#feature-categories)
3. [Tier 1: High Priority (Early Wins)](#tier-1-high-priority-early-wins)
4. [Tier 2: Medium Priority (Phase 2-3)](#tier-2-medium-priority-phase-2-3)
5. [Tier 3: Future Enhancements (Roadmap)](#tier-3-future-enhancements-roadmap)
6. [Implementation Sequence](#implementation-sequence)

---

## Executive Summary

The MVP provides **core functionality** — activities, attendance, and stamps. Post-MVP features focus on **user experience, security, and business intelligence**.

### Key Insight
Users fall into three categories:
- **Students**: Want transparency, easy registration, progress tracking
- **Presidents**: Want better control, analytics, easier activity management
- **Admins**: Want insights, oversight, data exports

Each tier below addresses one or more of these personas.

---

## Feature Categories

| Category | Scope | User Benefit |
|----------|-------|--------------|
| **Registration Management** | Approvals, questionnaires, prerequisites | Presidents get selective control; cheating reduced |
| **Attendance Security** | Rotating QR, volunteer mode, anti-cheating | Fair competition; prevents exploitation |
| **Student Experience** | Progress tracking, notifications, gamification | Students stay engaged; transparency |
| **President Analytics** | Real-time dashboards, export, insights | Data-driven management; easier reporting |
| **Admin Oversight** | Cross-org analytics, audit logs, moderation | University trust; compliance |
| **Integrations** | Email, SMS, integrations with student systems | Seamless workflows; better adoption |

---

## Benchmark: PU口袋校园 (Pocket University)

PU口袋校园 is positioned as a **“second classroom + student growth” super-app**. Based on their public materials (official website), their strongest pillars are:

- **Second-classroom transcript (成绩单)**: Generate a formal, exportable transcript from activity participation and credit rules
- **Credit / points operations**: Activity completion → credit awarding; configurable credit rules
- **Credit warning system (学分预警)**: Define credit thresholds and notify students who are below/above target
- **Check-in/out**: QR-based sign-in/out (and sometimes location-based check-in)
- **Data analytics + exports**: Multi-dimensional stats, reports, and visualization for schools
- **Data integration (数据打通)**: Sync basic info and exchange activity/credit data with other school systems
- **Multi-platform**: APP/H5/mini-program/PC/Web to fit different scenarios
- **Engagement modules**: Campus news/headlines, topic/discussion plaza, benefits/welfare center

### What CAMS should copy (adapt, not clone)

1. **Second Classroom Transcript** (fits CAMS perfectly)
  - CAMS already has the hard part (attendance integrity + stamps/certificates). Add a printable/exportable “Participation Transcript” per student.
2. **Credit/points + Credit Warning**
  - Map CAMS stamps/certificates/attendance to a “credit” concept and implement thresholds + warnings.
3. **School-ready analytics exports**
  - CSV/PDF exports and admin dashboards are a must-have for institutional adoption.
4. **Integration-first mindset**
  - Plan for roster sync (students/orgs), SSO, and data export APIs early to reduce friction for universities.

### What CAMS should NOT copy early

- **Generic social feed (话题广场) and entertainment content**: high moderation + low core value for MVP+1.
- **“Everything app” scope** (jobs, part-time, broad content): it’s a different product category and will slow down the core domain.

### CAMS differentiation (how we win)

- **Attendance security depth** (rotating QR, volunteer verification, multi-window guardrails) can be stronger than generic check-in systems.
- **President workflow tooling** (approvals, teams, dual registration tracks) can be best-in-class.
- **Auditability**: who approved/verified what, when.

---

# Tier 1: High Priority (Early Wins)

## 1️⃣ Registration Approval System

### Problem
Some activities require **selective registration**:
- Competitions with limited spots need evaluation
- Workshops need skill assessment
- Special events need pre-screening

Currently: First-come, first-served registration only.

### Solution: 3-Mode Registration

```
REGISTRATION_MODES:
├─ OPEN                  # Anyone can register (current MVP)
├─ QUESTIONNAIRE         # Students answer questions; president approves
└─ MANUAL_INVITE         # President invites specific students
```

### MVP Scope

**Phase 1 Implementation:**
- Add `registration_mode` to Activity
- Add `questionnaire_template` (JSON schema) to Activity
- Add `registration_answers` (JSONB) to Registration
- Add `approval_status` to Registration (PENDING, APPROVED, REJECTED)
- President dashboard shows pending registrations with answers
- President can bulk approve/reject

**What's New:**
- Endpoint: `POST /activities/{id}/registrations/{reg_id}/approve`
- Endpoint: `POST /activities/{id}/registrations/{reg_id}/reject`
- Endpoint: `GET /activities/{id}/pending-registrations`
- Schema changes for questionnaire display

### User Journey

**Student:**
1. Sees questionnaire when registering
2. Submits responses
3. Waits for approval
4. Gets notified when approved/rejected

**President:**
1. Sees "5 pending registrations" in dashboard
2. Reviews answers
3. Approves/rejects with optional feedback message
4. Activity auto-sends notifications to students

### Value
- ✅ Prevents misuse of limited-capacity events
- ✅ Better curation of participant pools
- ✅ Feedback mechanism for students
- ✅ Presidents get control they're asking for

### Effort
- **Backend**: 8-12 hours (service layer + endpoints)
- **Frontend**: 6-8 hours (forms, dashboard)
- **Database**: 2 new columns + JSON schema

---

## 1️⃣b Registration Types & Team Registration (Audience/Participant)

### Problem
Some activities need **two registration tracks** and **team-based entry**:
- Audience vs Participant (different quotas, rules, and eligibility)
- Teams for competitions (min/max size, leader approval)

Currently: Only one flat registration type, no team support.

### Solution: Registration Categories + Team Entities

```
REGISTRATION_CATEGORY:
├─ AUDIENCE
└─ PARTICIPANT

TEAM:
├─ name
├─ leader_id
├─ members[]
└─ status (PENDING, APPROVED, LOCKED)
```

### MVP Scope

**Phase 1 Implementation:**
- Add `registration_category` to Registration (AUDIENCE/PARTICIPANT)
- Add per-category capacity on Activity (e.g., `audience_capacity`, `participant_capacity`)
- Add `requires_team` and `team_size_min/max` to Activity
- Add Team model with leader + members
- Registration links to either `student_id` or `team_id`
- Validation: prevent exceeding category capacity and enforce team size rules

**What's New:**
- Endpoint: `POST /activities/{id}/teams` (create team)
- Endpoint: `POST /teams/{id}/invite` (invite members)
- Endpoint: `POST /teams/{id}/lock` (lock roster before deadline)
- Endpoint: `POST /activities/{id}/registrations` accepts `category` and optional `team_id`

### Value
- ✅ Supports competitions and formal events
- ✅ Allows dual quotas (audience seats vs participant slots)
- ✅ Reduces manual coordination for teams
- ✅ Enables fair selection & reporting

### Effort
- **Backend**: 12-16 hours (team model + validations + endpoints)
- **Frontend**: 8-12 hours (team UI + dual-track registration)
- **Database**: 2-3 migrations (Team, Membership, category fields)

---

## 2️⃣ Rotating QR Codes (Anti-Cheating)

### Problem
Current static QR is vulnerable to **screenshot sharing**:
- One student screenshots the code
- Shares in group chat
- 20 people "attend" without being present

Happens in: Large lectures, mandatory scholarship events, competitive activities.

### Solution: QR codes rotate every 7-10 seconds

```
Timeline:
10:00:00 → Token A generated
10:00:07 → Token B generated (accept both A & B for grace period)
10:00:14 → Token C generated (reject A, accept B & C)
10:00:21 → Token D generated (reject B, accept C & D)
...
```

### MVP Scope

**Phase 1 Implementation:**
- Add `current_qr_token`, `previous_qr_token`, `token_updated_at` to `AttendanceWindow`
- Background job / "lazy update" rotates token every 7 seconds
- Accept both current + previous token with grace period logic
- Frontend polls every 5 seconds for new token

**What's New:**
- Celery task or APScheduler: `rotate_qr_tokens()` every 7s
- Modified validation: accept `current_qr_token` OR `previous_qr_token`
- Database migration: 3 new columns

### User Journey

**President:**
1. Opens window for attendance
2. Display auto-updates with new code every ~7 seconds
3. No manual action needed

**Student:**
1. Scans code
2. Code is valid for ~14 seconds (current + grace)
3. Screenshot taken at T=0 is useless at T=8

### Value
- ✅ Eliminates screenshot sharing exploitation
- ✅ Fair competition for activities with limited spots
- ✅ Addresses the #1 abuse vector
- ✅ No friction for legitimate users

### Effort
- **Backend**: 6-10 hours (rotation logic + validation)
- **Frontend**: 2-3 hours (polling)
- **Database**: 1 migration, 3 columns
- **Infrastructure**: Add Celery/APScheduler task scheduler

---

## 3️⃣ Student Progress Dashboard (Completion of MVP Feature)

### Problem
Students see registrations in `GET /me/registrations` but **can't track attendance progress**:
- "Did I attend enough sessions for a stamp?"
- "How many more days do I need?"
- "Am I on track for the certificate?"

Currently: No unified view of progress.

### Solution: Tiered progress display

**Endpoint 1** (Lightweight Summary):
```
GET /me/participation-history
→ List of all activities with:
  - Title, dates, status
  - Sessions total vs attended
  - Completion %
  - Stamp eligibility (Yes/No/In Progress)
```

**Endpoint 2** (Detailed Drill-down — Already exists):
```
GET /activities/{id}/attendance/progress
→ Per-session breakdown:
  - Session name, date
  - Per-window attendance (Scanned/Not scanned)
  - Stamp rule details
  - Certificate eligibility
```

### MVP Scope

Already partially designed. Just needs:
- Add `ParticipationSummary` schema
- Implement `get_participation_history()` service method
- Add `GET /me/participation-history` endpoint

### User Journey

**Student:**
1. Clicks "My Progress"
2. Sees 5 activities: "60% complete", "80% complete", "100% complete"
3. Clicks one activity → sees per-session breakdown
4. Knows exactly what they need to do to get the stamp

### Value
- ✅ Transparency: Students know their status
- ✅ Motivation: Clear progress indicators
- ✅ Reduced support tickets: "Do I have the stamp?"
- ✅ Trust in the system

### Effort
- **Backend**: 4-6 hours (service + endpoint)
- **Frontend**: 2-3 hours (dashboard UI)
- **Database**: No changes (query optimization only)

---

## 4️⃣ Prerequisite Activities (Selective Gating)

### Problem
Some activities have **prerequisites**:
- "Advanced Workshop" requires "Beginner Workshop"
- "Competition Finals" requires "Qualifying Round"
- "Level 2 Training" requires "Level 1 passed"

Currently: No way to enforce this.

### Solution: Prerequisites list per activity

```
Activity.prerequisites = [
  { activity_id: 5, requirement: "COMPLETED" },
  { activity_id: 8, requirement: "MIN_3_SESSIONS" }
]
```

### MVP Scope

**Phase 1 Implementation:**
- Add `prerequisites` (JSON array) to Activity
- On registration, check if student meets all prerequisites
- Reject registration with "You must complete Activity X first"
- Show prerequisite info in activity details

**What's New:**
- Database migration: `prerequisites` JSONB column
- Service method: `check_prerequisites(student_id, activity_id)`
- Validation in registration endpoint

### User Journey

**Student:**
1. Tries to register for "Advanced Workshop"
2. Gets message: "Complete 'Beginner Workshop' first. You have 4/5 sessions."
3. Registers for prerequisite first

**President:**
1. Creates activity
2. Optionally selects prerequisites from list of past activities
3. System enforces them automatically

### Value
- ✅ Enforce skill progression
- ✅ Better event sequencing
- ✅ Universities love structured learning paths
- ✅ Reduces support burden

### Effort
- **Backend**: 6-8 hours (validation logic)
- **Frontend**: 4-5 hours (prerequisite selector UI)
- **Database**: 1 migration, 1 column

---

# Tier 2: Medium Priority (Phase 2-3)

## 5️⃣ Volunteer Attendance Mode (with Accountability)

### Problem
For events with **physical verification** (food handout, controlled entry):
- Need human verifier at each station
- Current QR mode doesn't track who verified
- No accountability for volunteers

### Solution: Volunteer-signed attendance

```
When opening an AttendanceWindow:
- Choose mode: STATIC_QR, ROTATING_QR, or VOLUNTEER
- If VOLUNTEER: assign volunteers to stations
- Volunteer scans student ID or QR
- System records: "Student A verified by Volunteer B at 2:30pm"
```

### Implementation

- Add `AttendanceMode` enum: STATIC_QR, ROTATING_QR, VOLUNTEER
- Add `verified_by_user_id` to `AttendanceCheck`
- Add volunteer assignment UI
- Add verification request endpoint for volunteers

### Value
- ✅ Prevents fraud (volunteers accountable)
- ✅ Food/swag distribution control
- ✅ "Who verified this?" audit trail
- ✅ Completes the attendance trinity

### Effort
- **Backend**: 10-12 hours
- **Frontend**: 8-10 hours
- **Database**: 2 migrations

### Note
Already designed in `/docs/designs/VOLUNTEER_VERIFICATION_MODE.md`

---

## 6️⃣ Real-Time Analytics Dashboard (Presidents)

### Problem
Presidents want to **monitor activity in real-time**:
- "How many students have attended so far?"
- "Which sessions are under-attended?"
- "Are we on pace to reach capacity?"

Currently: No analytics endpoint for presidents.

### Solution: Real-time dashboard

**Endpoints:**
```
GET /organizations/{org_id}/activities/{id}/analytics
→ {
  "registration_rate": 0.75,           # 75 of 100 max registered
  "attendance_rate": 0.55,             # 55 attended of 75 registered
  "session_breakdown": [
    { session: "Day 1", registered: 75, attended: 60, rate: 0.80 },
    { session: "Day 2", registered: 75, attended: 40, rate: 0.53 },
  ],
  "stamps_projected": 65,              # Based on current attendance
  "at_risk_students": []               # Students below 50% attendance
}

GET /organizations/{org_id}/dashboard
→ Summary of all activities (mini version of above per activity)
```

### Value
- ✅ Data-driven management
- ✅ Spot problems early (low attendance)
- ✅ Plan for future events better
- ✅ Impress stakeholders with metrics

### Effort
- **Backend**: 8-10 hours (aggregation queries)
- **Frontend**: 6-8 hours (charts, dashboard)
- **Database**: Query optimization, possibly materialized views

---

## 7️⃣ Notifications & Reminders

### Problem
Students forget events and miss deadlines. Presidents want confirmation.

### Solution: Multi-channel notifications

```
Types:
- Event registration confirmed
- Event starts in 24 hours
- Attendance window opening soon
- Stamp earned!
- Certificate issued
- Activity cancelled

Channels:
- In-app (notification center)
- Email (optional digest)
- SMS (via Twilio, optional)
```

### Implementation

- Add `NotificationPreference` model (email, SMS toggles)
- Add `Notification` table (user_id, type, status, read_at)
- Implement notification service
- Add Celery tasks for scheduled notifications
- Simple in-app notification bell

### Value
- ✅ Higher attendance rates (reminders work)
- ✅ Better user engagement
- ✅ Reduces support tickets ("When is the event?")
- ✅ Professional feel

### Effort
- **Backend**: 12-15 hours
- **Frontend**: 4-6 hours (notification UI)
- **Infrastructure**: Email service (SendGrid), SMS (Twilio)

---

# Tier 3: Future Enhancements (Roadmap)

## 8️⃣ Mobile App (Native or React Native)

### Why Post-MVP
Students want mobile-first:
- QR scanning on phone
- Push notifications
- Progress tracking

### High-Level Design
- React Native app
- Same backend API
- Native camera for QR scanning
- Push notifications (Firebase)

### Effort
- 40-60 hours for MVP mobile app

---

## 9️⃣ Admin Analytics & Export

### Why Post-MVP
Admins need **university-wide insights**:
```
- Organization performance (Which orgs have best participation?)
- Student participation (Scholarship evaluation data)
- Event ROI (Time investment vs attendance)
- Trend analysis (Is participation trending up/down?)
- CSV/PDF export
```

### High-Level Design
- Admin-only dashboard endpoints
- Bulk export (CSV, PDF)
- Advanced filters (date range, organization, activity type)
- Audit logs (Who created/modified what, when)

### Effort
- **Backend**: 16-20 hours
- **Frontend**: 12-15 hours

---

## 🔟 Gamification (Leaderboards, Badges)

### Why Post-MVP
Increases engagement:
```
- Leaderboard: Most attendance hours
- Badges: "Attended 10 events", "Perfect attendance"
- Level system: Bronze → Silver → Gold member
- Point system: Tied to specific achievements
```

### High-Level Design
- `Achievement` table (badge definitions)
- `StudentAchievement` table (earned badges)
- Leaderboard endpoint with caching
- Frontend display

### Effort
- **Backend**: 10-12 hours
- **Frontend**: 8-10 hours

---

## 1️⃣1️⃣ Advanced Attendance Modes

### Why Post-MVP
Different event types need different strategies:
```
- STATIC_QR: Current MVP (low security, high speed)
- ROTATING_QR: Phase 2 (anti-cheating)
- VOLUNTEER: Phase 3 (accountability)
- BIOMETRIC: Future (for high-security events)
- RANDOM_SPOT_CHECK: Future (lottery-based verification)
```

### Note
Roadmap documented in `ATTENDANCE_EVOLUTION.md`

---

## 1️⃣2️⃣ Organizational Roles (Organizers, Volunteers)

### Why Post-MVP
Some organizations need sub-roles:
```
Roles:
- ADMIN: Full control
- PRESIDENT: Main coordinator
- ORGANIZER: Can create activities, manage registrations
- VOLUNTEER: Can verify attendance
```

Currently: Just ADMIN, PRESIDENT, STUDENT.

### High-Level Design
- Expand `OrgRole` enum
- Permission matrix per role
- Activity delegation
- Permission checks throughout API

### Effort
- **Backend**: 12-15 hours
- **Frontend**: 8-10 hours

---

# Implementation Sequence

## Recommended Priority Order

### Wave 1 (Months 1-2 after MVP launch)
1. **Registration Approval System** (High impact, moderate effort)
2. **Registration Types & Team Registration** (Competitions + dual quotas)
3. **Student Progress Dashboard** (Quick win, high user value)
4. **Rotating QR Codes** (Addresses critical security gap)

### Wave 2 (Months 3-4)
5. **Prerequisite Activities** (Medium effort, good for structured events)
6. **Real-Time Analytics** (Presidents' #1 request)
7. **Volunteer Attendance Mode** (Completes attendance strategies)

### Wave 3 (Months 5-6)
8. **Notifications & Reminders** (Engagement driver)
9. **Organizational Roles** (Scalability)
10. **Mobile App** (If resources available)

### Future (6+ months)
11. **Admin Analytics & Export** (Compliance, scholarship support)
12. **Gamification** (Optional, engagement only)
13. **Advanced Attendance Modes** (If needed based on feedback)

---

## Feature Decision Matrix

| Feature | Value | Effort | Risk | Users | Priority |
|---------|-------|--------|------|-------|----------|
| Registration Approval | High | Medium | Low | Presidents | 1️⃣ |
| Registration Types & Teams | High | Medium | Low | Presidents | 2️⃣ |
| Progress Dashboard | High | Low | Low | Students | 3️⃣ |
| Rotating QR | High | Medium | Low | All | 4️⃣ |
| Prerequisites | Medium | Medium | Low | Presidents | 5️⃣ |
| Analytics Dashboard | High | High | Low | Presidents | 6️⃣ |
| Volunteer Mode | Medium | High | Medium | Presidents | 7️⃣ |
| Notifications | High | High | Low | Students | 8️⃣ |
| Org Roles | Medium | High | Medium | Admins | 9️⃣ |
| Mobile App | High | Very High | Medium | All | 🔟 |
| Admin Export | Medium | High | Low | Admins | 1️⃣1️⃣ |

---

## Success Metrics to Track

Once features launch, measure:
- **Registration Approval**: Reduction in low-quality registrations, president satisfaction
- **Progress Dashboard**: Increased student engagement, reduced support tickets
- **Rotating QR**: Reduction in duplicate attendance, event fairness
- **Prerequisites**: Event sequencing adoption, completion rates
- **Analytics**: Decision-making velocity (how fast presidents analyze data)
- **Notifications**: Click-through rates, attendance lift
- **Gamification**: DAU increase, session time

---

## Cross-Cutting Concerns

### All Features Need
- ✅ Permission checks (who can do this?)
- ✅ Audit logging (what changed, when, by whom?)
- ✅ Error messages (clear, actionable)
- ✅ Documentation (for API and users)
- ✅ Tests (unit + integration)

### Infrastructure Needs
- Celery or APScheduler for background jobs
- Notification service (email, SMS)
- Caching layer for analytics (Redis)
- File storage for exports (S3 or local)

---

## Questions to Address with Stakeholders

1. **MVP Feedback**: What pain points are students/presidents reporting?
2. **Cheating Severity**: How big is the screenshot-sharing problem?
3. **Integration Needs**: Should we integrate with university student info system?
4. **Mobile Priority**: Is a mobile app critical or optional?
5. **Compliance**: Any audit/compliance requirements for admins?
6. **Budget**: Do we have resources for infrastructure (Celery, Redis)?

---

**Next Steps:**
- Share this with product and stakeholders
- Get feedback on priorities
- Pick Wave 1 features
- Start detailed design on each feature
- Create engineering tickets
