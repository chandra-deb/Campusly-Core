# CAMS V1 Stakeholder Scope and Post-Funding Plan

**Date:** 2026-04-28  
**Audience:** University stakeholders (teachers and administration)  
**Purpose:** Show a stable, usable V1 today and a credible expansion plan after funding.

---

## 1) What V1 Delivers Now (Stable Showcase)

### Core value already demonstrated
- Secure login and role-based access (Student, President, Admin)
- Organization and activity management
- Student registration and withdrawal flows
- Attendance tracking foundation
- Student participation visibility for institutional review

### Programming competition support in V1
- Student profile captures competition platform handles (HackerRank in V1)
- Registration records are mapped to student identity and profile-linked handle data
- Organizers can map participants to external platform rankings after contests with consistent student ID mapping

### Why this matters for the university
- Reduces manual spreadsheet work
- Improves traceability from activity participation to student identity
- Builds groundwork for scholarship and performance analytics

---

## 2) Scope Lock for V1 (What We Intentionally Keep Small)

### In scope
- Reliable backend flows for activity lifecycle and registration
- Profile-based competition handle capture for supported platforms (HackerRank in V1)
- Stable data model choices that will not block future expansion

### Out of scope for V1 (explicitly deferred)
- Full dynamic form builder with complex validation rules
- Team-mode registration with advanced role composition
- Complete competition automation and all ranking integrations
- Rich analytics dashboards beyond essential reporting

### Reason for this scope decision
- Stakeholder showcase requires stability and clarity over feature breadth
- V1 is designed to prove value quickly and safely

---

## 3) Technical Strategy (How We Stay Fast Without Rework)

### V1 backend approach
- Use stable profile-linked competition handles for programming competition activities
- Keep validation minimal but safe for demo reliability
- Preserve clean service-layer architecture for easy extension

### Post-funding evolution path
- Add configurable per-role questionnaires
- Add team participation model (team leader, members, role-specific requirements)
- Add stronger backend validation engine for dynamic questionnaires
- Add competition result ingestion and richer profile-level analytics

### Architecture principle
- Build thin, stable increments now
- Avoid heavy rewrites by using extension-friendly schema decisions

---

## 4) Funding-Driven Roadmap (After Approval)

### Phase A: Questionnaire engine hardening
- Configurable question types (text, select, required, validation)
- Per-activity and per-role question sets
- Better response auditing

### Phase B: Team mode and role-aware registration
- Team creation and invite workflows
- Role-specific fields and constraints
- Team-level attendance and submission mapping

### Phase C: Competition intelligence
- Better mapping between student profiles/registrations and external contest identities
- Leaderboard alignment and report exports
- Participation trend views for faculty review

---

## 5) Stakeholder Ask

### What support is requested
- Funding and execution runway for implementation hardening
- Institutional support for pilot rollout across selected organizations
- Feedback loop from faculty to prioritize highest-value modules

### What stakeholders get in return
- A stable system they can evaluate immediately
- A realistic, phased scale-up plan
- A maintainable platform for long-term student activity governance

---

## 6) Demo Message (Suggested Closing)

V1 is intentionally stable and usable, not overloaded.  
It already solves real administrative pain and captures profile-linked competition participation data.  
With funding, this foundation will expand into configurable questionnaires, team-mode workflows, and stronger analytics without architectural rework.
