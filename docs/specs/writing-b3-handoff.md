# B3 collections handoff

Package: B3 (I1 coordinator). Baseline: 2026-11-15 specification and C1 G1.

Changed files: `app/services/writing/collections.py`,
`app/api/endpoints/writing/collections.py`,
`tests/test_writing/test_collections.py`.

Exports/integration: `collections.router` registered once in `app/api/routes.py`;
full paths, no additional prefix beyond main application's `/api`.

Delivered: normalized/casefold-unique names including deleted-name reservations,
private ownership checks, soft deletion preserving membership, strict PATCH and
membership bodies, post-first member locks, visible named-only SQL counts/lists,
NULL-safe membership cursors, idempotent membership mutation. Retained hidden
members can be reordered but cannot be newly added or publicly displayed.
Uses C1 `project_post_page`; no copied public identity projection.

Checks: `uv run pytest tests/test_writing/test_collections.py -q`:
**12 passed**, no warnings (12.49s). Covers response and stored effects for T17,
collection portions of T09/T12/T21, role/ownership portions of T07. No full
cross-package/browser acceptance claim.

Contracts changed: none. URL IDs use non-strict positive integer Path validation
because URL segments are strings; strict JSON request/response IDs are unchanged.
Dependencies outstanding: integrated Q1 acceptance and H5 walkthrough.
No deployment or production database access.
