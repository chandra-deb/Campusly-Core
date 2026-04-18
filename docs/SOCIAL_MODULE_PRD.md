# Product Requirements Document (PRD)

## Product
Campus Activity Management System (CAMS) - Social Module

## Document Version
- Version: 1.0
- Date: 2026-04-12
- Owner: Product + Backend Team
- Status: Draft for technical review

## 1. Background and Problem Statement
CAMS currently supports activity operations (publish, registration, attendance, stamps, certificates) but has limited social engagement mechanisms. Students and organizations need a structured communication layer for:
- Official updates (notices)
- Post-event storytelling (recaps)
- Student reflections and long-form content (blogs)
- Community interaction (likes/comments)

Without this, important updates are fragmented, post-event learning is lost, and student engagement signals are underutilized.

## 2. Vision
Build a campus-safe social layer inside CAMS where organizations and students can publish meaningful content, interact responsibly, and connect posts to activities for richer context and engagement.

## 3. Goals
1. Enable organizations to publish official notice posts and recap posts.
2. Enable students to publish long-form blog posts.
3. Enable community engagement via likes and comments.
4. Enable post-to-activity tagging to tie social discussion to activity lifecycle.
5. Provide moderation controls suitable for campus operations.
6. Generate analytics signals for admin insights and scholarship review context.

## 4. Non-Goals (V1)
1. Real-time chat or story-like ephemeral posts.
2. Advanced recommendation ML feed ranking.
3. Video hosting/transcoding pipeline.
4. Complex creator monetization or external social sharing workflows.
5. Deep nested discussions beyond lightweight threading.

## 5. Personas and User Needs
### 5.1 Student
Needs:
- Read official organization updates.
- Discover event recaps and related activity context.
- Publish reflective blog posts.
- Engage via likes/comments.

Success criteria:
- Can find relevant posts quickly.
- Can publish and manage own blog posts.
- Feels safe through reporting/moderation options.

### 5.2 President (Organization Representative)
Needs:
- Publish official notices and recaps under organization identity.
- Tag posts with related activities.
- Track engagement on organization posts.

Success criteria:
- Posting official updates is quick and structured.
- Posts are trusted as official communication.

### 5.3 University Admin (Head)
Needs:
- Moderate problematic content.
- View engagement trends by organization/activity.
- Export social engagement summaries.

Success criteria:
- Can resolve reports quickly.
- Can use social signals in reporting and evaluations.

## 6. Scope
### 6.1 In Scope (V1)
1. Post types:
- Organization Notice
- Organization Recap
- Student Blog

2. Post lifecycle:
- Draft
- Published
- Archived

3. Social interactions:
- Like/unlike posts
- Create/delete own comments
- Report post/comment

4. Discovery surfaces:
- Campus feed
- Organization feed
- Activity-related feed
- Student profile blog list

5. Moderation basics (Post-MVP / Phase 3):
- Report queue for admin
- Hide/restore/remove actions
- Moderation audit trail

### 6.2 Out of Scope (V1)
1. Livestreaming and live comments.
2. AI content generation inside composer.
3. Public internet-facing social pages.

## 7. User Stories
1. As a president, I can publish an official notice so students get reliable event updates.
2. As a president, I can publish a recap tagged to an activity so outcomes are documented.
3. As a student, I can write a long-form blog post about my activity experience.
4. As a student, I can like and comment on posts to engage with the community.
5. As a user, I can report harmful content.
6. As an admin, I can review reports and take moderation actions.
7. As a student, I can open an activity and see all tagged posts in one place.

## 8. Functional Requirements
### 8.1 Post Authoring
1. System shall support post creation for authorized users.
2. System shall enforce post type permissions:
- Notice/Recap: President (for owned organization) and Admin
- Blog: Student
3. System shall support draft autosave.
4. System shall support publish action with validation.
5. System shall support edit for draft and published posts (with revision metadata).
6. System shall support archive/unarchive by owner or admin.

### 8.2 Post Structure
Required fields:
- post_type
- title
- content
- visibility

Optional fields:
- cover_image_url (external URL string in V1, no direct upload)
- summary (max 500 chars)
- linked_activity_ids
- organization_id (required for org posts, null for student blogs)

Constraints:
- Content length: maximum 10,000 characters for blogs, 5,000 for notices/recaps.

### 8.3 Activity Tagging
1. System shall allow linking one post to one or more activities.
2. System shall display tagged posts on activity detail page.
3. System shall validate linked activities exist and are accessible to author role.
4. System shall restrict Student tagging to activities they have formally registered for or attended.

### 8.4 Feed and Discovery
1. System shall provide campus feed with pagination.
2. System shall provide organization-specific feed.
3. System shall provide activity-tagged feed.
4. System shall support filters by post type and date.
5. System shall support pinned official notices at organization feed level.

### 8.5 Likes
1. System shall allow authenticated users to like or unlike a post.
2. System shall enforce idempotency for like action.
3. System shall display like counts.

### 8.6 Comments
1. System shall allow authenticated users to comment on published posts.
2. System shall allow users to delete own comments.
3. System shall allow owners/admin to moderate comments.
4. System shall support top-level comments only in V1.
5. System shall not paginate comments in V1.

### 8.7 Notifications (V1-lite)
1. System shall notify users on:
- new comment on own post
- reply on own comment
- like on own post
- new post from followed organization (if follow exists in current model)

### 8.8 Moderation (Post-MVP / Phase 3)
1. System shall support report creation for posts/comments.
2. System shall provide a two-tier moderation queue:
- President moderation view for reports concerning their owned organization's posts.
- Global admin moderation queue for all reports (campus-wide).
3. System shall support actions:
- hide (presidents and admins)
- restore (presidents and admins)
- remove (admins only)
- warn (admins only)
4. System shall maintain moderation audit log.

### 8.9 Auditability
1. System shall store actor identity for official organization posts.
2. System shall store created_at/updated_at and action metadata.

## 9. Permission and Access Rules
1. Student:
- create/edit/delete own blog draft/published (subject to moderation lock)
- tag activities they are verifiably linked to (registered/attended)
- like/comment/report

2. President:
- create/publish/archive org notice and recap only for owned org
- edit org posts created by *any* active president of that org (not restricted to original author)
- moderate comments and review reports under own org posts (hide/unhide where policy allows)

3. Admin:
- global moderation and override permissions
- read analytics and export reports

4. Public visibility modes (campus scope only in V1):
- campus
- organization members only

## 10. Data Model (High-Level)
1. Post
- id
- post_type (notice|recap|blog)
- author_user_id (original creator)
- updated_by_user_id nullable (tracks last editor, useful for org posts)
- organization_id nullable (determines if it's an org post or student post)
- title
- summary nullable
- content
- status (draft|published|archived)
- visibility (campus|org_only)
- published_at nullable
- created_at
- updated_at

2. PostActivityTag
- id
- post_id
- activity_id
- created_at
- Unique(post_id, activity_id)

3. PostLike
- id
- post_id
- user_id
- created_at
- Unique(post_id, user_id)

4. PostComment
- id
- post_id
- user_id
- parent_comment_id nullable
- content
- status (active|hidden|removed)
- created_at
- updated_at

5. ContentReport
- id
- post_id nullable (FK constraint)
- comment_id nullable (FK constraint)
- reporter_user_id
- reason_code
- description nullable
- status (open|reviewing|resolved|dismissed)
- created_at
- resolved_at nullable

6. ModerationAction
- id
- post_id nullable
- comment_id nullable
- action_type
- actor_user_id
- reason
- created_at

## 11. API Requirements (Resource-Oriented)
### 11.1 Posts
- POST /posts
- GET /posts
- GET /posts/{post_id}
- PATCH /posts/{post_id}
- POST /posts/{post_id}/publish
- POST /posts/{post_id}/archive

### 11.2 Organization Posts
- POST /organizations/{org_id}/posts
- GET /organizations/{org_id}/posts

### 11.3 Activity Tags
- POST /posts/{post_id}/activity-tags
- DELETE /posts/{post_id}/activity-tags/{activity_id}
- GET /activities/{activity_id}/posts

### 11.4 Likes
- POST /posts/{post_id}/likes
- DELETE /posts/{post_id}/likes/me

### 11.5 Comments
- POST /posts/{post_id}/comments
- GET /posts/{post_id}/comments
- PATCH /comments/{comment_id}
- DELETE /comments/{comment_id}

### 11.6 Reports and Moderation (Post-MVP / Phase 3)
- POST /reports
- GET /admin/moderation/reports
- POST /admin/moderation/actions

## 12. UX Requirements
1. Post type must be clearly visible with distinct visual treatment.
2. Official organization posts must display organization badge and acting user traceability.
3. Composer shall provide type-based templates:
- Notice template
- Recap template
- Blog template
4. Activity tags shall be shown as chips and navigable.
5. Empty states shall include actionable CTA.
6. Mobile-first compatibility required.

## 13. Non-Functional Requirements
1. Performance:
- Feed API p95 < 400 ms for standard campus feed page size.
- Post detail API p95 < 300 ms excluding media CDN latency.

2. Reliability:
- Like/unlike and comment operations must be atomic and consistent.

3. Security:
- JWT-authenticated endpoints.
- Role and ownership checks via dependency injection.
- Input sanitization for rich text rendering.

4. Privacy and Compliance:
- Campus-only visibility in V1.
- Moderation logs retained for policy-defined period.

## 14. Metrics and Success Criteria
### 14.1 Adoption Metrics
1. Weekly active readers in social module.
2. Weekly active creators (org + student split).
3. % of activities with at least one tagged post.

### 14.2 Engagement Metrics
1. Avg likes per post by type.
2. Avg comments per post by type.
3. Recap publish rate for completed activities.

### 14.3 Quality and Safety Metrics
1. Report rate per 1,000 interactions.
2. Median report resolution time.
3. False-positive moderation reversal rate.

### 14.4 V1 Launch Targets (first 8 weeks)
1. >= 35% of completed activities have recap posts.
2. >= 25% of active students interact (like/comment) weekly.
3. Median moderation resolution < 24 hours.

## 15. Rollout Plan
MVP scope for initial launch is **Phase 1 only**. Moderation and reports are intentionally deferred to **Phase 3**.

### Phase 1 (MVP Core)
1. Post creation/publish (notice, recap, blog)
2. Feed list and detail
3. Likes
4. Excludes reports and moderation actions/queues

### Phase 2
1. Comments with single-level reply
2. Activity tagging surfaces
3. Basic notifications

### Phase 3
1. Moderation queue and actions
2. Admin analytics dashboard widgets
3. Export support for engagement reports

## 16. Dependencies
1. Existing auth and RBAC dependencies.
2. Organization ownership dependency checks.
3. Activity service for tag validation.
4. Notification infrastructure (or async worker fallback).

## 17. Risks and Mitigations
1. Risk: Content abuse/spam.
- Mitigation: rate limiting, reports, moderation queue, soft delete.

2. Risk: Confusion between official and personal identity.
- Mitigation: explicit author mode and visual badges.

3. Risk: Feed query performance degradation.
- Mitigation: indexes on post status/type/created_at and tag joins.

4. Risk: Scope creep into full social network.
- Mitigation: strict V1 non-goals and phased rollout.

## 18. Acceptance Criteria
### 18.1 MVP Core (Phase 1)
1. Authorized users can create and publish allowed post types.
2. Feed list and detail are available with pagination and filtering.
3. Likes are unique per user per post and reversible.
4. Moderation and report workflows are out of MVP scope.

### 18.2 Full V1 (All Phases)
1. Authorized users can create and publish allowed post types.
2. Activity tags can be added and appear in activity-related post listings.
3. Likes are unique per user per post and reversible.
4. Comments can be created and moderated with role constraints.
5. Report flow works end-to-end from user submission to admin action.
6. Feed, organization, and activity post lists are paginated and filterable.

## 19. Open Questions
1. Should student blogs allow organization co-authoring in future phases?
2. Should comments be enabled by default for all post types?
3. What is the default visibility for student blogs: campus or followers only (if follow exists later)?
4. Should recap template include mandatory outcome fields (attendance/winners/resources)?
5. What level of media uploads is acceptable in V1 operational budget?

## 20. Engineering Notes for CAMS Consistency
1. Keep endpoints thin; business rules in service layer.
2. Raise custom domain exceptions from services.
3. Return schema objects from services, not raw dicts.
4. Enforce role and ownership via API dependencies.
5. Use eager loading where related entities are shown in feed/detail views.

## 21. Suggested Next Artifacts
1. ERD for social entities and relationships.
2. API contract doc (request/response schemas and error matrix).
3. Migration plan with indexes and constraints.
4. Frontend component contract for post cards, composer, and moderation queue.

## 22. Chat Addendum (Post-V1, Controlled Rollout)

### 22.1 Why Chat (Strategic Fit)
Chat is introduced only to solve time-sensitive coordination gaps that feed and comments do not solve well:
1. Last-minute activity operations (location updates, urgent reminders, check-in issues).
2. Faster student Q and A before and during events.
3. Reduced registration drop-off caused by unresolved questions.

Chat is not a replacement for durable knowledge content. Official notices, recaps, and blogs remain system-of-record communication surfaces.

### 22.2 Positioning With Existing Social Module
1. Feed, notices, recaps, blogs, and comments remain the primary durable communication layer.
2. Chat is a complementary real-time layer for operational coordination.
3. For policy and auditability, official announcements should be posted in feed first; chat can optionally mirror summary alerts.

### 22.3 Scope (Chat V1.5)
1. Group chat:
- Organization chat groups.
- Activity chat groups.
2. One-to-one direct messaging:
- Any authenticated CAMS user can start a direct Tencent C2C conversation with any other active CAMS user for MVP.
- CAMS backend issues Tencent credentials and resolves target Tencent user identifiers; real-time messages are sent directly through Tencent Chat SDK.
- No mutual friend approval, shared organization membership, or shared activity participation is required in MVP.
3. Role-aware controls:
- Presidents and admins can post announcements/pinned messages.
- Students can participate according to membership and moderation policy.
4. Basic moderation operations:
- mute user
- remove member
- report message
- message recall where supported
5. Read/unread and push notifications for activity-critical updates.

### 22.4 Non-Goals (Chat V1.5)
1. Campus-wide open public chat.
2. Friend-request or mutual-consent workflow for direct messaging.
3. End-to-end encrypted custom protocol implementation.
4. Rich social features (story, livestream, reactions pack marketplace, etc.).

### 22.5 Platform and Architecture Decision
1. Tencent Chat SDK is the real-time transport and message engine.
2. CAMS backend remains policy authority:
- identity mapping
- group authorization
- direct-message identity resolution
- role and ownership enforcement
- moderation and audit ingestion
3. Client does not call admin REST APIs directly.
4. Admin REST API credentials and UserSig secrets stay server-side only.

### 22.6 Operational Rules
1. Chat group eligibility is derived from CAMS domain state:
- organization membership and role
- activity registration/participation status
2. Deterministic group mapping is required (org_id/activity_id to external_chat_group_id).
3. Membership changes must be synchronized on key domain events (register, withdraw, role change, activity archive).
4. Direct-message eligibility is intentionally open for MVP: any active authenticated CAMS user may message any other active CAMS user.
5. Webhooks/events must be persisted for moderation traceability.

### 22.7 Safety and Moderation Baseline
1. Campus code-of-conduct applies equally to feed/comments and chat.
2. Abuse handling SLA must be defined before rollout.
3. Minimum controls required before production launch:
- report queue integration
- moderator mute/kick tools
- audit log of actions
- repeat-offender escalation policy

### 22.8 Success Metrics (Chat-Specific)
1. Median response time to student operational questions.
2. No-show reduction for activities with chat enabled vs control.
3. Registration completion uplift for activities with pre-event Q and A chat.
4. Moderation load indicators:
- reports per 1,000 messages
- median moderation resolution time
- repeat violation rate

### 22.9 Release Gates
Launch chat only when all gates are met:
1. Feed + notifications V1 is stable in production.
2. Moderation queue and action tooling are operational.
3. RBAC and ownership checks for group access are validated.
4. Incident response playbook for abuse and outages is documented.

### 22.10 Decision Rule for Product Teams
Use this rule when choosing communication channel:
1. Durable and referenceable content -> feed post/comment.
2. Time-sensitive coordination -> chat.
3. Official policy/announcement -> feed first, optional chat mirror.
4. If moderation capacity is constrained -> delay chat expansion.
