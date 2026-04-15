# CAMS Storybook

This book explains why the Campus Activity Management System (CAMS) exists,
how people experience it, and how engineering decisions support that experience.

## Why This Book Exists

University activities often run across paper forms, spreadsheets, and isolated
coordination channels. The result is slow registration handling, weak
attendance evidence, and limited visibility for scholarship and performance
evaluation.

CAMS is designed as a centralized platform that makes participation tracking
trustworthy, operations scalable, and decision-making data-driven.

## What CAMS Solves

- No single source of truth for activity lifecycle and participation records
- Registration processes that are hard to verify as fair
- Attendance proofs that are manual, delayed, or easy to dispute
- Heavy manual workload for stamp and scholarship checking
- Limited organization-level and university-level performance visibility

## Current Scope And Next Direction

Already implemented in the product:

- Registration and withdrawal flows with FIFO waitlist handling
- Organizer-controlled publication and registration configuration
- QR attendance with dynamic token strategy and volunteer operations
- Participant history and attendance statistics
- Flexible role-aware and team-aware registration schemas
- Organizer-defined registration questionnaires
- Stronger organization management workflows and internal operations

Planned evolution:
- Optional learning and evaluation modules
- Multi-university benchmarking and collaboration capabilities

## How To Read This Storybook

1. Start with why CAMS exists and which user pain points drive design.
2. Follow Student, President, and Admin journeys end-to-end.
3. Study feature behavior before moving into architecture internals.
4. Use ADR links to understand trade-offs behind key decisions.

This storybook is a narrative guide. Canonical source documents remain in:

- [Features](../../features/README.md)
- [Architecture](../../architecture/README.md)
- [Decisions](../../decisions/README.md)

For writing operations and chapter status tracking, use:

- [Writing Progress Tracker](11-writing-progress-tracker.md)


## Chapter Navigation

- Next: [Why CAMS](00-why-cams.md)
