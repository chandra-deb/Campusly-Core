# Campus Writing

Implementation contract: [v1 specification](../specs/campus-writing-v1.md).
Implementation evidence: [integration](../specs/writing-integration.md) and
[acceptance matrix](../specs/writing-acceptance.md).

H5 ships only the student/general writing view, as requested. There is no separate
administrator console or navigation entry. Protected moderation, report queues,
audit and author-reveal APIs remain available to authorized administrators.

## Availability and roles

`WRITING_ENABLED` defaults to `false`. Config and administrator moderation remain
available when disabled; ordinary writing operations return `WRITING_DISABLED`.
Set the same environment-backed values on every backend instance. H5 discovers
availability through authenticated `GET /api/writing/config`.

Students and presidents have identical writing rights. Administrators read,
report, and moderate, but do not publish, like, comment, create collections, or
contribute reads. All content requires an active authenticated CAMS account.

Admin provisioning (`POST /api/auth/register/admin`) requires an existing active
administrator's access token; public and student callers cannot self-assign
administrator privileges. There is no public first-admin exception. Provision
the first trusted administrator out of band through an operator-controlled
database workflow. If public admin signup was previously deployed, review
existing administrator accounts and deactivate unauthorized ones before rollout;
this change does not revoke previously issued accounts automatically.

### Deferred backend review issues

Review issues **2** (unverified-account re-registration conflicting with retained
writing FKs) and **3** (missing shared write-abuse throttling) remain unresolved,
deferred at the user's request. Reproduction conditions and fix acceptance
criteria are tracked in [Campus Writing follow-ups](../../todos.md#campus-writing-follow-ups).

## Student behavior

- Save empty or partial private drafts, then publish when length rules are met.
- Publish at most once per **UTC calendar day**. Deletion or moderation does not
  return the slot. The client displays the server's reset instant in local time.
- Posts contain body text only; there is no title field or title length setting.
- Publication fixes anonymity and activity links. Subsequent body edits
  preserve publication ordering and display an edited marker.
- Anonymous posts and their author's replies never carry a public identity.
  Administrators may identify an author only after committing a reasoned audit.
- Reflections require any valid attendance check, not all attendance windows.
  They do not grant academic, attendance, stamp, or certificate credit.
- Collections organize the writer's own named published posts and never enter
  the campus feed. Invisible posts cannot be exposed by stale membership.
- Comment deletion and author/admin hiding are independent. A removed root may
  remain as an identity-free tombstone when visible replies still exist.

## Controlled rollout checklist

Post-title removal is migration `f24a7b9c103e` (`alembic upgrade head`). It
permanently drops existing title values while retaining post bodies and other
metadata. A downgrade restores an empty title column, not the deleted values.
Clients must stop sending `title`; create/update requests reject it as an
unknown field, and post responses and writing limits no longer include it.

1. Run migrations against a disposable PostgreSQL database and verify a single
   head, constraints, indexes, metadata agreement, and existing-table retention.
2. Ship backend/schema with the flag disabled. Do not run a schema downgrade as
   a routine feature rollback once writing exists.
3. Complete T01–T24 under the student-only scope amendment, including real
   concurrent sessions, anonymous cross-surface privacy, failed-audit reveal
   behavior, integrated student H5 flows and backend moderation acceptance.
4. Confirm account re-registration/deletion is compatible with writing RESTRICT
   FKs. Do not erase attribution or audit evidence to work around constraints.
5. Enable a controlled trial with consented real authorship. No fabricated
   engagement or administrator-authored student posts.
6. Monitor error codes, latency, moderation age, audit failures, and read-only
   counter reconciliation. Never log body text, reasons, or identity mappings.

Stopping the trial means disabling writing consistently across instances, not
dropping its data. Keep moderation available for investigation. Counter repairs
require a deliberate ops transaction, never a GET-side repair.

Deployment is a separate authorized operation; these implementation changes do
not authorize enabling the feature or accessing a deployed database.
