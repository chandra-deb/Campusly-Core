# ADR-0003: MVP Attendance Anti-Cheat Strategy

## Status

Accepted

## Date

2025-12-01

## Context

The attendance system needs anti-cheating measures to prevent students from:
1. Sharing QR screenshots with absent friends
2. Scanning once and leaving early
3. Having one student scan for multiple friends
4. Exploiting leaked QR codes

We evaluated multiple anti-cheat approaches with varying complexity and effectiveness.

### Options Evaluated

| Approach | Complexity | Effectiveness | Privacy Impact |
|----------|------------|---------------|----------------|
| Multiple windows per session | Low | High | None |
| Rotating QR codes (30-sec refresh) | High | Very High | None |
| Verification codes (3-digit on projector) | Medium | Very High | None |
| Geolocation checking | Medium | Medium | High |
| Device fingerprinting | Medium | Medium | Medium |
| IP address analysis | Low | Low | Low |

## Decision

For the MVP, we will implement only:

1. **Multiple attendance windows per session** — Students must scan at different times (e.g., check-in, midway, check-out)
2. **Time-bound QR codes** — Each window has opens_at/closes_at timestamps
3. **Duplicate scan prevention** — Database unique constraint on (window_id, student_id)
4. **Registration verification** — Only registered students can scan

We explicitly **defer** these features:
- Rotating QR codes
- Verification codes
- Geolocation
- Device fingerprinting
- Behavioral analysis

## Rationale

### Why Multiple Windows is Sufficient for MVP

Multiple windows per session provide strong anti-cheat because:
- **Screenshot sharing becomes impractical** — Need multiple screenshots at different times
- **Physical presence enforced** — Can't be home AND at venue at 3 different times
- **Simple implementation** — Already supported by our data model
- **No privacy concerns** — No location tracking or device identification

### Why We Defer Other Measures

1. **Rotating QR codes** — Requires WebSocket or polling on frontend, significant complexity
2. **Verification codes** — Requires frontend changes, extra step for students
3. **Geolocation** — Privacy concerns, GPS spoofing apps exist, indoor GPS unreliable
4. **Device fingerprinting** — Privacy concerns, adds complexity, only detects after-the-fact

### Extensibility

Our design allows adding these features later:
- `AttendanceWindow` can add `use_verification_code`, `verification_seed` fields
- `AttendanceCheck` already has `device_info` field for future fingerprinting
- Service layer is structured to add new validation steps

## Consequences

### Positive

- Simple MVP that works well for most use cases
- No privacy concerns (no location/device tracking)
- Fast to implement
- Easy to explain to students and presidents

### Negative

- Determined cheaters could coordinate (scan each other's phones at different times)
- No real-time presence verification

### Mitigation

- For high-stakes activities, presidents can create more windows
- Future phases can add verification codes for critical events
- Behavioral analysis can flag suspicious patterns for manual review

## Related

- Feature: [Attendance System](../features/attendance.md)
- API: [Attendance API](../api/attendance.md)
