# Related Activities — Finalized V1 Plan

**Status:** Backend implemented; migration not yet run on PostgreSQL; frontend integration pending  
**Scope:** Link independently created activities for management navigation  
**Decision:** Keep the existing activity registration and Redis Stream pipeline unchanged. Team registration is deferred.

## 1. Product decision

An event may contain multiple independently managed activities. Presidents create each activity through the existing workflow and then link existing activities from an activity's control panel.

Example:

```text
Robotics event (an implicit group, not another registerable activity)
├── Robotics competition — Participants — All days
├── Robotics competition — Audience — Day 1
└── Robotics competition — Audience — Day 2
```

Each member remains a complete activity with its own ID, registration rules, capacity, sessions, attendance windows, QR codes, stamps, certificates, reviewers, and lifecycle.

Linking is organizational metadata and navigation only. It does not change how an activity operates.

### Explicit non-goals

- Team registration, team rosters, and team capacity.
- Registration options, audience/participant enrollment roles, or session-scoped registration.
- Changes to `ActivityRegistration`, `RegistrationWaitlist`, or their uniqueness constraints.
- Changes to Redis keys, Lua admission, registration events, or registration workers.
- Shared attendance sessions, QR codes, capacity, deadlines, or award rules.
- Automatic enrollment, withdrawal, cancellation, or publication across related activities.
- Cross-organization groups, nested groups, group merging, or multiple groups per activity.
- Student-facing related-activity discovery or event-wide analytics in V1.
- A separate event creation screen, group administration screen, or group lifecycle.

## 2. Grouping semantics

Use an implicit `ActivityGroup`, rather than arbitrary pairwise links or a parent activity.

- An activity belongs to zero or one group.
- A group belongs to exactly one organization.
- All activities in a group must belong to that organization.
- No activity is the main, parent, or privileged member.
- Related activities are every other activity in the same group.
- Group membership is symmetric and transitive: linking A with B, then B with C, makes A, B, and C mutually related.
- Selecting "unlink" removes an activity from the entire group, not just from one pairwise relationship.
- Group membership may be changed independently of activity publication status. Linking does not publish, expose, or modify any member's operational state.

The group is created automatically on the first successful link between two ungrouped activities. V1 has no required group name; the panel displays "Related activities." An event title can be added later without changing registrations.

### Link behavior

| Source activity | Selected activity | Result |
|---|---|---|
| Ungrouped | Ungrouped | Create one group and attach both |
| Grouped | Ungrouped | Attach the selected activity to the source's group |
| Ungrouped | Grouped | Attach the source to the selected activity's group |
| Same group | Same group | Successful no-op; do not create duplicates |
| Group A | Group B | Reject with conflict; do not merge or silently move either activity |
| Same activity ID | Same activity ID | Reject as invalid |
| Different organizations | Different organizations | Reject as invalid, including for admins |

The UI must explain that selecting an already-grouped activity joins its whole group. It must not imply that this creates an isolated A-to-B link.

### Unlink behavior

- Clear the selected activity's `group_id`.
- Do not alter any other member's records.
- Preserve all registrations, sessions, attendance, awards, and Redis state.
- An already-ungrouped activity returns success without changing anything.
- Retain singleton and empty group records in V1; they grant no behavior or access. Do not automatically dissolve groups or introduce cleanup races. Cleanup can be added separately if needed.

## 3. Data model and migration

```mermaid
erDiagram
    Organization ||--o{ ActivityGroup : owns
    Organization ||--o{ Activity : owns
    ActivityGroup o|--o{ Activity : groups
    Activity ||--o{ ActivityRegistration : receives
    Activity ||--o{ ActivitySession : schedules
```

### New table: `activity_groups`

| Field | Definition |
|---|---|
| `id` | Integer primary key |
| `org_id` | Required organization FK, indexed; `ON DELETE RESTRICT` |
| `created_by` | Nullable user FK for provenance; `ON DELETE SET NULL` |
| `created_at` | Timezone-aware creation timestamp |

A group's `org_id` is immutable. Creation provenance is not an ownership rule: management rights continue to come from the organization's active president or existing admin override.

### Existing table: `activities`

Add only:

```text
group_id: nullable integer FK → activity_groups.id
          indexed
          ON DELETE SET NULL
```

Enforce the same-organization invariant when changing membership, under the same transaction and locks used for linking. There must be no general update field that bypasses the linking service. If activity organization reassignment is added in the future, it must preserve this invariant or explicitly unlink first.

### Migration strategy

1. Create `activity_groups`.
2. Add nullable `activities.group_id`, its FK, and an index.
3. Existing activities remain ungrouped; no automatic grouping or registration backfill.
4. Do not touch registration, waitlist, attendance, award, competition, or Redis schemas.
5. Downgrade removes group membership and the new group table only. Warn that grouping metadata is lost; operational activity data remains.

No registration downtime, worker drain, or Redis counter migration is required for this additive design. Normal deployment and database migration precautions still apply.

## 4. Backend organization

Follow the existing thin-endpoint, service, schema, and dependency patterns.

### Proposed files

- `app/models/activity_group.py`: group table model.
- `app/models/activity.py`: nullable membership FK and relationship.
- `app/models/__init__.py`: model registration.
- `app/schemas/related_activity.py`: request and response schemas.
- `app/services/related_activity_service.py`: grouping transactions and related/candidate queries.
- `app/api/dependencies/activities.py`: reuse existing management verification; add a focused dependency for verifying both activities on link requests.
- `app/api/endpoints/activities.py`: thin management endpoints.
- A new revision under `alembic/versions/`.
- New focused tests under `tests/test_related_activities/`.

Avoid changing existing activity response contracts in V1. The new related-activities endpoint supplies membership and navigation metadata separately. Do not add `group_id` to the ordinary create/update request bodies.

Services return Pydantic response schemas. Business errors use `ValidationError`, `ConflictError`, and `NotFoundError`; permission verification uses the existing `AuthorizationError` pattern. Do not introduce service-layer `HTTPException`.

## 5. API contract

Paths below are relative to the existing activities router prefix.

### GET `/activities/{activity_id}/related-activities`

Management-only list for an activity's control panel.

Query parameters: `skip=0`, `limit=20` (maximum 100).

Response shape:

```json
{
  "activity_id": 101,
  "group_id": 7,
  "total": 2,
  "related_activities": [
    {
      "id": 102,
      "title": "Robotics competition — Audience — Day 1",
      "status": "PUBLISHED",
      "start_date": "2026-11-20T09:00:00Z",
      "end_date": "2026-11-20T16:00:00Z"
    }
  ]
}
```

- Exclude the current activity.
- Return `group_id: null`, `total: 0`, and an empty list for standalone activities.
- For a singleton group, return its group ID with no related activities.
- Sort by start date ascending, null dates last, then activity ID for deterministic pagination.
- `total` is the count before pagination; it need not equal the current page length.
- Return navigation summaries, not registrations, questionnaires, reviewer lists, or sensitive settings.

### GET `/activities/{activity_id}/link-candidates`

Management-only picker for existing activities.

Query parameters: optional title search `q`, plus `skip` and `limit` with the same bounds as above.

- Scope to the source activity's organization, including draft activities the manager is authorized to manage.
- Exclude the source and current group members.
- If the source is grouped, exclude candidates in a different group.
- If the source is ungrouped, allow grouped candidates and include their group ID so the UI can explain that the source will join that group.
- Return activity summaries, candidate group IDs, and total count with deterministic ordering.
- Treat the picker as advisory; POST must recheck current state and permissions.

### POST `/activities/{activity_id}/related-activities`

Request schema: `RelatedActivityLinkRequest`.

```json
{
  "related_activity_id": 102
}
```

- Verify management permission on both activities.
- Apply the link behavior table in one transaction.
- Return `200` with a `RelatedActivityLinkResponse` containing the source ID, selected activity ID, and resulting group ID.
- Repeated requests for members of the same group are successful no-ops.
- Use `400` for self-linking or authorized cross-organization linking, `403` for insufficient permission, `404` for a missing resource, and `409` for different existing groups.
- Do not create registrations, copy sessions, publish activities, or emit registration events.

### DELETE `/activities/{activity_id}/activity-group`

Remove this activity's membership from its whole group.

- Verify management permission on this activity.
- Return `204`, including when already ungrouped.
- No cascading operational changes.
- To remove a related activity shown in a row, call this endpoint using that selected activity's ID. The UI must say "Unlink from group," not "Delete activity."

## 6. Authorization and security

Use `ActivityPermissionVerifier.verify_modification_permission()` or focused dependencies built on the same rules:

- Active president of the owning organization: allowed.
- Admin: retain the current activity-management override.
- Reviewer/trainer-only access: not sufficient to link, unlink, or view this management picker.
- Ordinary student, volunteer, or inactive president: not allowed.

Do not rely on `created_by`, frontend visibility, or group membership as permission checks. A management link never grants rights to its destination. Every destination control-panel request continues to enforce its own existing authorization.

Both activities must be independently authorized before linking. The shared-organization rule still applies to admins. Related activity summaries, including drafts, are only available through these management-authorized endpoints in V1.

## 7. Transactions and concurrency

Linking must be atomic:

1. Resolve and authorize the source and selected activity through dependencies.
2. In the service transaction, lock both activity rows in ascending ID order.
3. Refresh/re-read their membership under the locks; do not act on stale ORM values from dependency checks.
4. Recheck same-organization and grouping-state invariants.
5. Create a group if necessary and apply both membership changes.
6. Commit once, or roll back every change.

Unlinking locks the selected activity row before clearing its membership. All new membership mutations must use the same service and locking discipline. There are no automatic group deletions or merges in V1, avoiding an additional group-lifecycle lock protocol.

Concurrent linking/unlinking may yield a valid serialized result or a documented conflict, but must not orphan a partly completed link, merge distinct groups, or place an activity in multiple groups.

## 8. Control-panel experience

### President workflow

1. Create activities independently through the current workflow.
2. Open one activity's control panel.
3. Open the "Related activities" section.
4. Select "Link existing activity."
5. Search/select an eligible activity from the same organization.
6. Confirm grouping, especially when joining an existing group.
7. Refresh the related-activities list.
8. Select "Open control panel" on a related activity.

Example:

```text
Current: Robotics competition — Participants

Related activities
  Audience — Day 1     Published     [Open control panel] [Unlink from group]
  Audience — Day 2     Draft         [Open control panel] [Unlink from group]

[Link existing activity] [Leave group]
```

Navigation uses the destination activity's existing control-panel route and ID. Switching must reload destination-specific sessions, rosters, permissions, and settings; do not retain the previous activity's operational state.

No frontend control-panel route is assumed by this backend plan. Use the actual frontend application's route when implementing the UI. Include a confirmation for leaving/unlinking that explains only grouping changes, not registrations or the activity itself.

## 9. Operational boundaries and accepted trade-offs

- Audience and participant activities have separate sessions and QR windows even if they describe the same physical event time.
- A schedule/location change in one activity does not update others automatically.
- Each activity is published, completed, cancelled, and awarded independently.
- Each activity keeps its own registration capacity and waitlist.
- A student may register for more than one related activity, including overlapping ones, subject to existing rules. Grouping introduces no new overlap or mutual-exclusion rule.
- Grouping does not deduplicate stamps/certificates or prevent independently configured awards across members.
- Existing activity-count-based rules still count each member as an activity. In particular, an organization block expressed as a number of activities is not converted into a number of event groups.
- Grouping neither aggregates nor reserves shared venue capacity. Organizers must configure separate activity capacities to fit their real venue limits.
- Future event reporting must distinguish total registrations, distinct registered students, and actual attendees; grouping alone does not calculate them.
- With no participation-role schema in V1, use clear activity titles/descriptions to distinguish audience and participant activities. Do not infer permissions or award eligibility by parsing titles.

These trade-offs are intentional consequences of treating members as separate activities, not defects to hide behind the group.

## 10. Implementation sequence

### Step 1 — Additive persistence

- [x] Add the group model, nullable activity FK, and relationships.
- [ ] Add and validate migration upgrade/downgrade against a test database. (Migration `d2f4a8b61c37` written; not yet run against PostgreSQL.)
- [ ] Confirm all existing activities and registrations remain unchanged.

### Step 2 — Service and authorization

- [x] Add request/response schemas.
- [x] Add focused permission dependencies using existing management rules.
- [x] Implement list/candidates/link/unlink operations and transactional locking.
- [x] Keep registration services, Redis configuration, workers, and scheduler behavior untouched.

### Step 3 — API and integration tests

- [x] Add the four management endpoints.
- [x] Verify thin handlers, custom exceptions, pagination, and response schemas.
- [x] Update API documentation and frontend integration instructions. (See `docs/FRONTEND_RELATED_ACTIVITIES_GUIDE.md`.)

### Step 4 — Frontend integration

- [ ] Add the related-activities list and candidate picker.
- [ ] Add link, unlink, and leave-group confirmations.
- [ ] Switch between existing control panels using activity IDs.
- [ ] Handle permission changes and stale membership conflicts by refreshing state.

The frontend is a separate integration deliverable if its control-panel source is not in this repository. Do not build an unrelated new frontend to implement this plan.

### Step 5 — Regression validation and release

- [ ] Run focused related-activity tests, then existing registration/competition tests.
- [ ] Verify the registration worker path and activity-scoped Redis state remain unchanged.
- [ ] Deploy the additive migration and backend before enabling UI actions.
- [ ] Leave team registration for a subsequent, separately designed feature.

## 11. Acceptance tests

### Group behavior

- Two ungrouped activities become one group.
- Adding an ungrouped activity from either side produces the same group membership.
- A linked activity shows all siblings, not just the activity it was linked from.
- Repeating a link creates no duplicate group or membership.
- Self-link and cross-organization link are rejected without partial writes.
- Different groups cannot be merged through the link endpoint.
- Unlink removes only the selected membership; remaining members stay related.
- Repeated unlink succeeds; empty and singleton groups cause no UI errors.
- Missing IDs, deterministic pagination, title search, and null dates are covered.
- Concurrent links/unlinks preserve the documented invariants.

### Permissions

- Active organization president and existing admin override work.
- Reviewer-only users, volunteers, ordinary students, and inactive presidents are denied.
- Draft summaries are not exposed through these endpoints without management permission.
- Direct destination access is checked independently of the navigation link.

### Registration and attendance isolation

- Registering for A does not register or waitlist the student for B.
- Unlinking A changes no registration or attendance data.
- A full activity does not consume capacity in a sibling.
- Redis receipts, counters, and registration events remain activity-scoped and unchanged.
- Membership changes do not emit registration events or trigger lifecycle actions.
- A registration in A does not grant attendance eligibility in B.
- Existing registration, approval, withdrawal, waitlist, competition, and attendance behavior remains unchanged.

## 12. Definition of done

A president can link independently created, same-organization activities from an activity's control panel; see the entire related set from any member; navigate to each member's existing controls; and unlink membership safely. Existing registration, Redis Stream persistence, attendance, awards, and activity lifecycle remain independent and unchanged. Team registration is not included.
