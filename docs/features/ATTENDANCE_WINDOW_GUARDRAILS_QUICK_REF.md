# Quick Reference: Attendance Window Guardrails

## TL;DR

Presidents can **only** create attendance windows that fall completely within the session's `start_time` and `end_time`.

---

## ✅ What Works

```
Session: 09:00 - 17:00

Allowed Windows:
├─ 09:00 - 09:30 ✅ (starts at session start)
├─ 09:30 - 10:00 ✅ (fully within)
├─ 14:00 - 14:30 ✅ (fully within)
├─ 16:30 - 17:00 ✅ (ends at session end)
└─ Live at 16:45, 10 min duration ✅ (closes at 16:55)
```

---

## ❌ What Doesn't Work

```
Session: 09:00 - 17:00

Blocked Windows:
├─ 08:30 - 09:30 ❌ (starts before session)
├─ 16:30 - 17:30 ❌ (ends after session)
├─ 16:50 - 17:00 ❌ (only 10 min for 30 min duration)
└─ Live at 08:45 ❌ (before session start)
```

---

## Error Messages

| Scenario | Error | Code |
|----------|-------|------|
| Live window too late | "Closing time would be 17:20, exceeds session end (17:00). Use 10 minutes max" | 400 |
| Scheduled opens early | "Window cannot open before session start. Requested: 08:30, Session starts at: 09:00" | 400 |
| Scheduled closes late | "Window cannot close after session end. Requested: 17:30, Session ends at: 17:00" | 400 |
| Window overlaps existing | "Overlaps with existing window 1 (09:00 - 09:30)" | 409 |

---

## Code Location

**Service Layer**: [app/services/attendance_service.py#L192-L290](../../app/services/attendance_service.py#L192-L290)  
**Endpoint**: [app/api/endpoints/attendance.py#L43-L94](../../app/api/endpoints/attendance.py#L43-L94)  
**Full Docs**: [ATTENDANCE_WINDOW_GUARDRAILS.md](ATTENDANCE_WINDOW_GUARDRAILS.md)
