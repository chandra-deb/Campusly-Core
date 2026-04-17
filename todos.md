TODO: fix the add attendance window endpoint

TODO: Every Session should have start time and end time.
TODO: Remove the total_windows attribute from the Session class.

TODO: Stamp DB hardening (deferred):
- Add DB constraint/index to prevent duplicate active stamp issuance per student+rule.
- Add constraint/index for unique stamp rule name per activity.
- Add optional source session reference for PER_SESSION stamp auditability.
- Add cross-table integrity check so stamp.activity_id matches stamp_rule.activity_id.

these todos has front end implications, so they should be discussed with the front end team before implementation.