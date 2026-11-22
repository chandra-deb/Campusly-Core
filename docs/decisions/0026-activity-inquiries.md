# ADR 0026 and business specification amendment v0.5 — Activity inquiries

This amendment extends v0.4 UC-04 and ADRs 0024/0025 for the authorized local milestones. Link join, notices, pinning, permanent deletion and one room per activity retain their v0.4 semantics.

| Joined actor | Public | Private history and replies | Assignment and group management |
|---|---|---|---|
| Student | Read and send | Own student-initiated inquiries | None |
| Activity responder | Read and send | All current and past inquiries in assigned activity while assigned | None |
| Activity organization's active president | Read and send | All current and past inquiries | Assign or revoke a joined student, publish notices, pin and delete |

Membership is necessary for conversation access. A president can manage without joining. Assignment grants no rights outside this activity. Revocation removes responder-derived access immediately on subsequent authorization. A student's own inquiries remain visible. New assignments can recover earlier inquiries by reading history from the beginning. Replies inherit their parent's audience. Forged, cross-room and inaccessible parents have the same unavailable response. Client IDs bind the normalized intent and audience. Private mode or a leading /private command starts an inquiry addressed to support. A reply cannot switch audiences. Notices are public.

Reuse the existing timeline instead of adding DM rooms. Store owner and parent on durable messages. Order new messages by a monotonic time-based integer so a gap does not count hidden posts. Legacy cursor values remain valid. Private events require current authorization at delivery, with failure closed. The public Redis channel carries only public events. Deletion cascades conversation state. Downgrade must refuse while private records exist to prevent accidental disclosure.

Verification covers assignment and revocation, public-only management, retry, forged parents, pagination, cursor probing, upgrade and rollback, and private/public socket delivery across reconnect and deletion.
