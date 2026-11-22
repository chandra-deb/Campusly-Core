# Campusly Activity Messaging — Business & UX Specification

**Version:** v0.4 — Approved
**Date:** 2026-11-21
**Approved:** 2026-11-21 by the product owner; supersedes v0.3.
**Supersedes:** v0.3 (2026-11-20)
**Purpose:** Define user-visible behavior and business rules for the first activity-group messaging release, with a clean future integration path for AI and automation.
**Scope boundary:** This document describes *what the product does*. It does not prescribe Go, Python, tables, APIs, or deployment choices.
**Decision notation:** **[Agreed direction]** = explicitly discussed and selected; **[Proposed]** = a recommended default still open to review; **[Future]** = deliberately not required for initial messaging release.

## Changes from v0.3 (approved simplifications, 2026-11-21)

1. **No participation-status badges.** The entire status-display concept is removed. Status is a registration-domain concern, not a messaging UI concern.
2. **Link-based joining.** Any authenticated student who follows the group link in an Activity Announcement post joins that activity's group. The existing writing/posting feature carries the link; organization-authored posts are a later change.
3. **No removal, blocking, suspension or moderation** in the initial release. No member removal, no read-only room, no message edit/delete tooling.
4. **President-only control.** The president of the organization creates activities, controls the group, publishes notices and deletes the group. Letting a president add other student organizers (with the same automation rights) is explicitly **[Future]**.
5. **Two group states only: exists or deleted.** No draft-only, read-only, archived or auto-close states; no automatic group removal. Groups are created automatically when the president creates an activity; the president can manually **hard-delete** a group.

## 1. Product intent

Campusly provides one shared, members-only group conversation for each organized activity. Any authenticated student who follows the group link published in that activity's announcement post can enter and participate. Official communication, questions and routine coordination happen there instead of in a separate WeChat activity group. AI assistance and workflow automation must later operate *inside the same group and president workspace*, without replacing the core messaging flow.

### Success looks like

- A student can find the activity discussion through the link in the Activity Announcement post, without a second invitation or chat app.
- Joined students can ask questions and read replies in the same shared conversation.
- The president can publish and pin official notices and can delete a group when it is no longer needed.
- The room continues functioning normally when future AI or automation components are turned off or fail.

### Non-goals of the messaging MVP

No participation-status badges or status display; no participation-attempt or registration-based auto-join; no member removal, blocking, suspension or moderation tools; no direct/private messages; no one-to-one support chats; no separate per-session chat rooms; no video/voice calling; no sophisticated social feed, rich media, reactions or advanced mentions; no unconstrained workflow builder; no requirement for AI to be available before messaging launches; no additional organizer roles beyond the president.

**Terminology:** “Public group” means one shared discussion visible to *students who joined via the link*, not an internet-public chat or an open chat for every Campusly account.

## 2. Core business objects (conceptual)

- **Activity:** existing Campusly activity, owned by an organization; can have sessions, tracks, teams and different participation states. Creating an activity automatically prepares its group.
- **Activity group:** the one primary shared communication space attached to that activity. The group is not a new type of activity or registration.
- **Group member:** an authenticated student who followed that activity's group link. Membership is not derived from registration, waitlist or allocation.
- **Join link:** the reference published in the Activity Announcement post that admits an authenticated student to that activity's group.
- **Notice:** a president-authorized official announcement, prominently presented in the same group and optionally pinned. A notice is not a separate private conversation.
- **President:** the organization president, who controls the activity, its group, official notices and group deletion. **[Future]** The president may designate students as organizers at the organization level, then select which organizer is in charge of a particular activity. Holding organizer status does not make a student in charge of every activity.

## 3. Group creation and lifecycle

### BR-GRP-01 — Exactly one primary group per activity [Agreed direction]

- A group is tied to an **activity**, not to a specific event session, registration track or calendar date.
- Multiple activities have different groups and histories. An organization can have several groups over time even if it rarely runs activities concurrently.
- Repeated creation or publishing operations must not cause duplicate primary groups.

### BR-GRP-02 — Automatic creation when the president creates an activity [Agreed direction]

1. The president creates an activity in Campusly.
2. Campusly automatically prepares its single activity group. There is no separate group-creation or group-invitation step in the normal flow.
3. The group exists independently of the activity's registration or attendance state; registration opening, closing, capacity and activity dates do not create, close or remove it.
4. The group link is published by the president in an Activity Announcement post (see BR-JOIN-01). Students can join from that post; joined students can return to the discussion from the activity page or their activities list.

**If group provisioning is temporarily unavailable:** the activity must not appear to have a functioning group when it does not. Show an explicit “Discussion temporarily unavailable” state and recover without generating duplicate groups. [Proposed]

### BR-GRP-03 — Only two group states [Agreed direction]

| Situation | Group behavior |
|---|---|
| President creates an activity | Group is automatically created and exists. |
| Activity draft, published, active, completed, canceled or archived | Group is unchanged. No automatic closing, read-only, archiving or removal. |
| President deletes the group | Group is **hard-deleted**: the group, its membership records and its message history are permanently removed. No restore path in this release. |
| Group deleted, activity still exists | The activity is not changed, and no new group is automatically created. |

Deleting a group does not cancel registrations, waitlist positions, attendance, stamps, scholarship records, certificates or team membership. No automatic closing date is fixed because there is no automatic closing at all.

## 4. Joining the group (link-based)

### BR-JOIN-01 — The Activity Announcement post carries the link [Agreed direction]

- The link is provided in an **Activity Announcement post** published through Campusly's existing writing/posting feature.
- For this release, the president publishes that post **as a student author** using the existing feature; no organization-authored posting capability is assumed. Enabling organizations to post is **[Future]**.
- The announcement post remains an ordinary post in the writing feature. This spec only relies on it carrying a usable group link; it does not require changes to writing-feature rules.

### BR-JOIN-02 — Any authenticated student with the link can join [Agreed direction]

- An authenticated student who follows the group link becomes an active member of that activity's group.
- No registration, waitlist entry, participation attempt, approval or allocation is required. Joining must not create or imply a registration, waitlist position or seat.
- The link is bearer-style and freely forwardable. Because removal and blocking are out of scope, a forwarded link stays valid until the group is hard-deleted. This is an accepted MVP limitation, recorded in §11.
- An unauthenticated visitor, a disabled account, or a student who follows an invalid/deleted-group link cannot join; show a clear unavailable state instead.
- Joining is idempotent: following the same link again does not create duplicate membership or duplicate messages.

### BR-JOIN-03 — Cross-activity isolation [Agreed direction]

A link to Activity A's group grants access only to Activity A. Membership in one group never grants access to another activity's group, and president authority is scoped to the president's own organization/activity.

## 5. Shared group messaging experience

### FR-CHAT-01 — Familiar, group-only conversation [Agreed direction]

- All joined students can send and read messages in a **single shared conversation**.
- Messages are chronological and show author and time. Official notices and president posts are visually distinguishable from ordinary chat; there are no participation badges or status labels.
- Primary entry is the link in the Activity Announcement post. Returning members can re-enter from the activity page or their activities list. Non-members see no group entry and cannot discover the group except through the link.
- No direct/private messaging, no public-vs-private channels and no personal AI chat in this scope.
- The group supports text messages and history. Loading, empty, offline, sending and failed-send experiences must be clear. There is no read-only room state in this release.

### FR-CHAT-02 — Basic interaction [Proposed default]

- Send text; view history and new messages; indicate a pending/failed send and allow retry without duplicate posting.
- Basic @mentions may be added if they provide value for president interactions, but are not a blocker for the messaging MVP.
- Message editing, deletion and moderation are **out of scope** for this release.

## 6. Official notices and president communication

### FR-NOTICE-01 — Official announcements in the same space [Agreed direction]

- The president can publish a **notice** that is visually distinguishable from participant chat messages.
- Notices have a prominent destination: a latest-notice banner/pin plus a simple notice history accessible from the group. They must not be lost in casual chat.
- The president can correct, withdraw or unpin notices with visible attribution.
- Students read notices in the same group; notices do not imply a second private conversation.

### FR-NOTICE-02 — Scheduling and automation readiness [Agreed direction + staged delivery]

- The product concept includes **publishing now**, **scheduling an approved notice for later**, and eventually **posting on a defined activity trigger** (e.g., registration closes).
- **Messaging MVP:** manual notices and pinning by the president are required. A scheduled notice may be a small follow-on release if it competes with durable messaging and the Cloud report deadline.
- **Future extension:** reusable automation triggers, conditions and actions; an AI assistant can draft a notice, but the president reviews/approves before publication unless a separately authorized automation policy says otherwise.
- Posts made by schedules/automation must be labeled as official system-delivered notices; they must not be falsely attributed to a human who did not post them.
- Existing notification providers are outside this spec; an in-group notice and an external push/SMS are separate outcomes.

## 7. President controls

### FR-PRES-01 — Activity-group overview [Agreed direction]

The president sees the current activity, number of group members, discussion entry and official notices. Multi-activity navigation exists but is not the main dashboard focus. There is no member-removal control and no status filter in this release.

### FR-PRES-02 — President deletes the group [Agreed direction]

- The president can manually delete a group. A clear confirmation must state that this **permanently removes the group, its membership and its message history**, and that it does **not** affect the activity or any registration/attendance records.
- Deletion is a **hard delete** with no restore path in this release. There is no automatic group removal of any kind.
- After deletion, the link no longer works and the group is not recreated automatically.

### FR-PRES-03 — President-only authority [Agreed direction]

- For this release, all management capability is exposed through a single **organization-manager capability** whose only holder is the president. In practice this covers notice publishing/pinning and group deletion.
- **[Future]** The president may designate eligible organizers at the **organization level**, then **select which organizer is in charge of a particular activity**. An in-charge organizer exercises the same management and AI-automation capability for that activity. Being an organizer of the organization does **not** automatically put someone in charge of every activity, and no other role grants these powers implicitly. This capability is deliberately not part of this release.

## 8. Permission model (proposed)

| Actor / state | Read messages | Send messages | Publish / pin notice | Delete group |
|---|---|---|---|---|
| President of the organization | Yes | Yes | Yes | Yes |
| Authenticated student who joined via the link | Yes | Yes | No | No |
| Authenticated student who has not joined | No | No | No | No |
| Unauthenticated visitor | No | No | No | No |
| Group hard-deleted | No (group no longer exists) | No | No | No |

Official activity information outside the group remains governed by its own visibility policy. There are no removed, suspended, read-only or archived member/group states in this release.

## 9. Business use cases and acceptance criteria

| ID | Use case | Acceptance test (user-visible) |
|---|---|---|
| UC-01 | Auto-create one group | Creating one activity prepares exactly one primary group; republishing cannot create duplicates. |
| UC-02 | Announcement post with link | President publishes an Activity Announcement post with the group link via the existing writing feature, as a student author. |
| UC-03 | Join via link | Any authenticated student following the link joins the group without registration, waitlist or invitation; no registration record is created. |
| UC-04 | Shared chat | Joined students exchange text in one conversation; no private/DM UI exists and no status badge appears. |
| UC-05 | Cross-activity isolation | A link to Activity A never grants access to Activity B; president authority is scoped to their own organization. |
| UC-06 | Publish / pin notice | President publishes a clearly marked official notice; student finds it in the banner/pin or notice history without searching chat. |
| UC-07 | Unpin notice | President unpins a notice; group chat history remains intact. |
| UC-08 | Returning member | Returning member sees missed messages without duplicates. |
| UC-09 | Permission safety | Non-members cannot read/post; members cannot publish notices or delete the group. |
| UC-10 | Activity state changes | Completing, canceling or archiving an activity leaves the group unchanged; no automatic closure or removal. |
| UC-11 | President deletes group | After confirmation, the group, membership and history are permanently gone; the link fails; no automatic recreation; activity and registrations unchanged. |
| UC-12 | Failed send | A failed send is marked as failed and can be retried without duplicate posting. |

### Typical user story — student joins from an announcement

**Given** an Activity Announcement post with the group link, **when** an authenticated student follows it, **then** Campusly admits them to that activity's group and they can read and send messages immediately. No registration attempt, waitlist entry or status label is involved.

### Typical user story — president cleanup

**Given** a group the president no longer needs, **when** the president confirms **Delete group**, **then** the group, its membership and its message history are permanently removed; the activity and all registration/attendance records remain unchanged.

## 10. Future AI and automation integration — contract only

The messaging product must allow a future organization-configurable assistant to appear as an **identified automated participant** in the same shared conversation. It can observe authorized messages, decide when responding would be useful, respond when directly mentioned (or acknowledge inability), read permitted activity facts through authorized application capabilities, and escalate to the president. The assistant's display name and emoji/avatar may be customized; it must not impersonate a human. Its responses are subject to ordinary message safety and access rules. There is no AI-specific or private chat room in the MVP.

Future assistants and automation can react to business events such as `message posted`, `activity updated` or `scheduled notice due`. The core message experience cannot depend on whether any AI service is present or available. The future AI may draft official notices, but publishing requires president review or separately approved automation rules. AI/automation actions are authorized through the same **organization-manager capability** as human management actions, evaluated at call time. **[Future]** An organizer the president puts in charge of an activity inherits these automation rights for that activity automatically; no per-tool permission rewrite should be needed.

The assistant must not infer or display participation status: that concept is outside this product's messaging scope.

## 11. Open decisions and agreed future direction

1. **Link presentation:** exact wording/placement of the link in the Activity Announcement post. The bearer-style link and its validity until group hard-delete are **accepted as-is** — irreversibility is not a concern for this release, and no revocation capability is planned.
2. **Hard-delete confirmation and audit:** exact confirmation UX, and whether a deletion audit record is needed despite no history retention.
3. **Notice timing:** is scheduled notice publishing part of the first messaging release or a follow-up milestone? Ability to support it later is required.
4. **Post editing/deletion and moderation:** explicitly deferred; define in a later release.
5. **Future organizer model — agreed direction, mechanics still open:** organizer eligibility is **organization-wide**, but it does **not** make every organizer (or every member) in charge of every activity. The president **selects which eligible organizer is in charge of a particular activity**, and assignment/revocation is a president action. Only the details remain to be specified when built: how the org-level eligible pool and the per-activity in-charge assignment are represented, and whether an in-charge organizer may delegate further.
6. **Group provisioning failure UX:** wording and recovery behavior when automatic group creation fails.

**Document is approved as the business/UX baseline for the messaging MVP (2026-11-21).** This approval covers the document only; it does not authorize code, schema, deployment, Notion, or milestone-completion changes.

The local v0.5 amendment defines private activity inquiries, inherited reply audiences and responder permissions. [Amendment and ADR 0026](../decisions/0026-activity-inquiries.md)
