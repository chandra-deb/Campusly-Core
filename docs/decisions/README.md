# Architecture Decision Records (ADR)

This folder contains Architecture Decision Records documenting significant technical decisions made in the CAMS project.

## What is an ADR?

An ADR is a document that captures an important architectural decision along with its context and consequences. It helps future developers understand **why** certain decisions were made.

## ADR Format

Each ADR follows this structure:

```markdown
# ADR-NNNN: Title

## Status
Accepted | Proposed | Deprecated | Superseded by ADR-XXXX

## Context
What is the issue or situation?

## Decision
What was decided?

## Consequences
What are the trade-offs?
```

## Index

| ADR | Title | Status | Date |
|-----|-------|--------|------|
| [0001](./0001-sync-registration-with-postgres-locking.md) | Sync Registration with PostgreSQL Locking | Accepted | - |
| [0002](./0002-apscheduler-for-background-jobs.md) | APScheduler for Background Jobs | Accepted | 2025-11-30 |
| [0003](./0003-mvp-attendance-anti-cheat-strategy.md) | MVP Attendance Anti-Cheat Strategy | Accepted | 2025-12-01 |
| [0004](./0004-student-registration-status-calculation.md) | Student Registration Status Calculation | Accepted | 2025-12-10 |
| [0005](./0005-public-participants-endpoint.md) | Separate Public Participants Endpoint | Accepted | 2025-12-11 |
| [0007](./0007-atomic-registration-vending-machine.md) | Atomic Registration "Vending Machine" Pattern | Accepted | 2025-12-26 |
| [0008](./0008-use-redis-codes-for-email-verification-and-password-reset.md) | Redis Codes for Email Verification and Password Reset | Accepted | 2026-03-11 |
| [0023](./0023-campus-writing-feature.md) | Campus Writing Feature (Reflective Posts) | Accepted | 2026-11-15 |
| [0024](./0024-waitlist-promotion-email-channel.md) | Email Channel for Waitlist-Promotion Notifications | Accepted | 2026-11-27 |
| [0025](./0025-attendance-reminder-notification.md) | Three-Hours-Before Attendance Reminder | Accepted | 2026-11-27 |
| [0028](./0028-resend-smtp-quota-fallback.md) | Resend Daily-Quota Fallback to University SMTP | Accepted | 2026-12-18 |
| [0029](./0029-campusly-branded-transactional-emails.md) | Campusly Branded Transactional Emails | Accepted | 2026-12-18 |
| [0030](./0030-related-activities-roles.md) | Related Activities & Multi-Role Participation | Accepted | 2026-12-26 |

## Adding a New ADR

1. Create a new file: `NNNN-short-title.md`
2. Use the next available number
3. Follow the format above
4. Update this README index
