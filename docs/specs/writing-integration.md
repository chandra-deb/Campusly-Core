# Campus Writing implementation evidence

## Current scope — student-only H5

The user requested a single general/student view during implementation. I1
removed the separate administrator H5 pages, components, route constants,
page guard and Me shortcut. Nine student writing routes remain. Reflection
behavior tests were retained under `modules/writing/tests/`. Protected backend
moderation/report/audit/reveal APIs and their tests remain unchanged; no identity
or role safeguards were relaxed. The spec and agent plan record this override.
The browser walkthrough now covers student flows only; moderator behavior is
verified through backend acceptance tests, not an administrator UI.

## Final verification

- `uv run pytest tests/test_writing tests/test_auth tests/test_migration_history.py tests/test_deployment_migrations.py -q`:
  **261 passed, 1 skipped**, 174.33s. The single skip is the explicitly opt-in
  browser walkthrough, which was executed successfully separately.
- `WRITING_BROWSER_TEST=1 uv run pytest tests/test_writing/test_browser.py -q --tb=short --show-capture=no`:
  **1 passed**, 71.81s. Real Chrome, actual built H5, real HTTP/bearer login and
  disposable PostgreSQL; no intercepted API responses or production services.
  Verified reflection eligibility, save/reload, publication, qualified read,
  like, comment/reply, author hiding/tombstone and report, plus durable facts,
  counters, unchanged attendance and zero registration/stamp/certificate writes.
- Student-only H5 `npm run test`: **184 passed**, no failures/skips.
- Student-only H5 `npm run type-check`: passed.
- Final normal-config `npm run build:h5`: passed after the disposable-browser
  build; no test-server URL is left in the final build. Existing stale
  Browserslist/uni upgrade notices are informational.
- Screenshot evidence under `/tmp/opencode/campus-writing-browser/`:
  `student-preview.png`, `peer-detail.png`, `author-tombstone.png`,
  `student-reported-post.png`. Synthetic disposable campus data only. The first
  three were visually inspected for readable wrapped text, escaped plain-text
  display, student controls and retained reply/tombstone context. They are
  viewport captures, not comprehensive mobile/accessibility certification.
- Working-tree whitespace checks pass in both repositories. Existing user
  changes remain unstaged and preserved. No commits, deployment or production
  migrations were performed; `WRITING_ENABLED` remains false by default.

### Remaining operational limitations

No mini-program verification, exhaustive device/keyboard accessibility audit or
production load claim. Collection ordering uses server order with explicit
position updates; existing numeric positions are not part of public responses.
Account re-registration with retained writing facts requires deliberate ops
handling because attribution/daily-slot/audit foreign keys do not cascade.
The administrator console is intentionally absent under the user's amendment;
moderation uses the protected backend API. Deployment and enablement remain
separate authorized operations, not part of this implementation.

## G0 inventory (2026-11-15)

- Backend: `/home/chandra/Projects/CAMS`, branch `features/social`.
- H5: `/home/chandra/Projects/cams-h5`, branch `main`, initially clean.
- Existing backend changes retained: `docs/decisions/README.md`,
  `docs/features/README.md`, `.zed/`, ADR-0023 and `docs/specs/`.
- Actual Alembic head before writing: `d41c82f790ab`.
- No repository-local `AGENTS.md` found in either repository.
- Specification baseline: supplied 2026-11-15 documents and accepted ADR-0023.
- Parent agent owns I1/shared integration files. C1 owns backend foundation,
  F0 owns frontend shared contracts, Q1 owns independent acceptance files.
  Subsequent work-package transitions are recorded in handoffs.

## Ownership schedule

- Q1 completed the committed-seed concurrency harness and transitioned to B1.
- I1 additionally owns B3 collections and its package tests, retaining shared-file
  integration ownership. B3 HTTP tests are prepared against the frozen spec.
- B2 and B4 have separate agents with exclusive service/router/test scopes;
  dependent implementation consumes C1's handoff rather than parallel schemas.
- F0 owns shared frontend infrastructure; UI packages follow its handoff.
- More than four slots are used where independent ownership permits; the guide's
  four-slot wave schedule is illustrative, not a shared-file ownership change.

## Release policy

No deployment is authorized. Writing remains disabled by default. Test databases
must use `tests/database.py`, never the application's database URL. A completed
implementation is not a release claim without integrated T01–T24 evidence.

## Integration assessment

- Authentication uses active DB-backed `get_current_user`, `get_student_profile`,
  and `require_admin`; the token-only student shortcut is not appropriate here.
- `/auth/me` returns server-backed `user_type`. The H5 model types it explicitly;
  shared role hydration determines student writing controls. The administrator
  H5 guard and shortcut were subsequently removed under the student-only scope.
- Existing physical account removal is `_delete_unverified_user` in
  `app/services/auth_service.py`, used during re-registration. Writing RESTRICT
  FKs intentionally prevent removing attribution/fact rows. Before enablement,
  ops must account for unverified accounts that have writing facts; do not
  replace RESTRICT with cascade to unblock re-registration. No unrelated
  account-deletion behavior is changed in this feature.
- All environment templates keep `WRITING_ENABLED=false`.

## Baseline checks (before domain integration)

- `uv run pytest tests/test_migration_history.py tests/test_deployment_migrations.py -q`:
  **14 passed**. This is the existing deployment/history baseline, not T22.
- H5 `npm run test`: **34 passed** before writing packages.
- H5 `npm run type-check`: passed before writing UI integration.
- H5 `npm run build:h5`: passed before writing UI integration (outdated
  Browserslist data warning only).
- H5 focused route/auth hydration tests: **4 passed**. Concurrent bootstrap and
  administrator page hydration share the role request; late responses/failures
  cannot populate or log out a different account.
- `uv run pytest tests/test_auth.py -q`: no tests ran; that legacy path does not
  exist. This is not an auth regression pass.
