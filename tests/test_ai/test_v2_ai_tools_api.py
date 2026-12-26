"""Real-PostgreSQL tests for extended `pa-<user_id>` credential minting and `/ai-tools/v2/*` routes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import uuid

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password
from app.messaging.tokens import AGENT_SCOPES, MESSAGING_AUDIENCE
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
    VerificationMode,
    WaitlistStatus,
)
from app.models.messaging import AIPersonalDm
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.session_volunteer import SessionVolunteer
from app.models.student import Student
from app.models.user import User
from app.models.volunteer_scan_log import VolunteerScanLog
from tests.test_ai.test_ai_tools_api import (
    _b64url_decode,
    _mint_ai_jwt,
    ai_tools_env,  # noqa: F401 (pytest fixture)
)


async def _mk_student(
    db_session: AsyncSession,
    *,
    name: str,
    university_id: str,
    dept: Department = Department.CST,
    year: int = 3,
    is_active: bool = True,
) -> tuple[User, Student]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name=name,
        user_type=UserType.STUDENT,
        is_active=is_active,
    )
    db_session.add(user)
    await db_session.flush()
    stu = Student(
        user_id=uid,
        student_id=university_id,
        department=dept,
        year=year,
    )
    db_session.add(stu)
    await db_session.flush()
    return user, stu


async def test_pa_agent_credential_minting_and_revocation(
    client, db_session, ai_tools_env  # noqa: F811
):
    _, ai_priv, msg_pub = ai_tools_env
    org = Organization(name="CESS", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra", university_id="STU-2023-0001")
    assert pres_stu.id
    role = OrganizationRole(
        student_id=pres_stu.id,
        org_id=org.id,
        role=OrgRole.PRESIDENT,
        is_acting=True,
        is_active=True,
    )
    db_session.add(role)
    await db_session.flush()

    cred_tok = _mint_ai_jwt(ai_priv, scope="agents:credential")
    pa_sub = f"pa-{pres.id}"

    # 1. Unregistered pa-<user_id> returns 404 + Cache-Control: no-store
    r_404 = await client.post(
        f"/ai-tools/v1/agents/{pa_sub}/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_404.status_code == 404
    assert r_404.headers.get("cache-control") == "no-store"

    # 2. Register active ai_personal_dms -> 200 valid Messaging agent JWT
    db_session.add(
        AIPersonalDm(
            user_id=pres.id,
            conversation_id=uuid.uuid4(),
            agent_sub=pa_sub,
            status="active",
        )
    )
    await db_session.flush()

    r_ok = await client.post(
        f"/ai-tools/v1/agents/{pa_sub}/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.headers.get("cache-control") == "no-store"
    tok = r_ok.json()["token"]
    h_b64, p_b64, s_b64 = tok.split(".")
    msg_pub.verify(_b64url_decode(s_b64), f"{h_b64}.{p_b64}".encode("ascii"))
    payload = json.loads(_b64url_decode(p_b64))
    assert payload["kind"] == "agent"
    assert payload["sub"] == pa_sub
    assert payload["aud"] == [MESSAGING_AUDIENCE]
    assert payload["scope"] == " ".join(AGENT_SCOPES)
    assert 0 < payload["exp"] - payload["iat"] <= 600

    # 3. Revoke acting president role -> immediately returns 403 permission_denied!
    role.is_active = False
    db_session.add(role)
    await db_session.flush()

    r_revoked = await client.post(
        f"/ai-tools/v1/agents/{pa_sub}/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_revoked.status_code == 403
    assert r_revoked.json()["error"] == "permission_denied"
    assert r_revoked.headers.get("cache-control") == "no-store"


async def test_ai_tools_v2_routes_context_activities_attendance_students_and_validate(
    client, db_session, ai_tools_env  # noqa: F811
):
    _, ai_priv, _ = ai_tools_env

    org_a = Organization(name="CESS", is_active=True)
    org_b = Organization(name="Robotics", is_active=True)
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    assert org_a.id and org_b.id

    pres, pres_stu = await _mk_student(db_session, name="Chandra", university_id="STU-2023-0001")
    vp, vp_stu = await _mk_student(db_session, name="VP User", university_id="STU-2023-0002")
    rahim1, r1_stu = await _mk_student(
        db_session, name="Rahim Ahmed", university_id="STU-2023-0012", dept=Department.CST, year=3
    )
    rahim2, r2_stu = await _mk_student(
        db_session, name="Rahim Khan", university_id="STU-2022-0104", dept=Department.AI, year=4
    )
    ghost, _ = await _mk_student(
        db_session, name="Rahim Inactive", university_id="STU-2021-9999", is_active=False
    )
    assert pres_stu.id and vp_stu.id and r1_stu.id and r2_stu.id

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=vp_stu.id,
                org_id=org_a.id,
                role=OrgRole.VICE_PRESIDENT,
                is_active=True,
            ),
        ]
    )

    now = datetime.now(timezone.utc)
    today_start = now - timedelta(minutes=30)
    today_end = now + timedelta(hours=3)
    future_start = now + timedelta(days=5)
    future_end = future_start + timedelta(hours=3)

    pub_act = Activity(
        org_id=org_a.id,
        created_by=pres.id,
        title="Python Workshop",
        description="Hands-on Python 3.12",
        category="Technology",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.ACTIVE,
        entry_mode=ActivityEntryMode.REGISTERED,
        max_participants=60,
        has_waitlist=True,
        waitlist_max=10,
        reviewer_emails=["reviewer@nuist.edu.cn"],
        questionnaire_schema={"questions": [{"id": "q1", "type": "text", "label": "Goal?", "required": True}]},
        start_date=today_start,
        end_date=today_end,
    )
    draft_act = Activity(
        org_id=org_a.id,
        created_by=pres.id,
        title="Secret Draft Hackathon",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.DRAFT,
        start_date=future_start,
        end_date=future_end,
    )
    team_act = Activity(
        org_id=org_a.id,
        created_by=pres.id,
        title="Team Cup",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.PUBLISHED,
        registration_mode="TEAM",
        team_size_min=2,
        team_size_max=4,
        team_grace_seconds=1800,
    )
    foreign_act = Activity(
        org_id=org_b.id,
        created_by=pres.id,
        title="Foreign Org Event",
        type=ActivityType.GENERAL,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add_all([pub_act, draft_act, team_act, foreign_act])
    await db_session.flush()
    assert pub_act.id and draft_act.id and team_act.id and foreign_act.id

    s_today = ActivitySession(
        activity_id=pub_act.id,
        session_number=1,
        session_date=today_start.date(),
        start_time=today_start,
        end_time=today_end,
        location="Engineering Hall B201",
        status=SessionStatus.ACTIVE,
    )
    s_draft = ActivitySession(
        activity_id=draft_act.id,
        session_number=1,
        session_date=future_start.date(),
        start_time=future_start,
        end_time=future_end,
        location="Lab 101",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add_all([s_today, s_draft])
    await db_session.flush()
    assert s_today.id and s_draft.id

    # Two registered students, 1 attendance window (active now), 1 scanned, 1 unscanned, 1 volunteer on shift
    db_session.add_all(
        [
            ActivityRegistration(
                activity_id=pub_act.id,
                student_id=r1_stu.id,
                status=RegistrationStatus.REGISTERED,
            ),
            ActivityRegistration(
                activity_id=pub_act.id,
                student_id=r2_stu.id,
                status=RegistrationStatus.REGISTERED,
            ),
            RegistrationWaitlist(
                activity_id=pub_act.id,
                student_id=vp_stu.id,
                status=WaitlistStatus.WAITING,
            ),
        ]
    )
    win1 = AttendanceWindow(
        session_id=s_today.id,
        window_number=1,
        qr_token="qr-tok-v2-test-1",
        opens_at=now - timedelta(minutes=10),
        closes_at=now + timedelta(minutes=20),
        is_active=True,
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    vol1 = SessionVolunteer(
        session_id=s_today.id,
        student_id=r1_stu.id,
        assigned_by_user_id=pres.id,
        secret_key="shift-secret",
        shift_started_at=now - timedelta(minutes=15),
        is_active=True,
    )
    db_session.add_all([win1, vol1])
    await db_session.flush()
    assert win1.id and vol1.id

    chk1 = AttendanceCheck(
        student_id=r1_stu.id,
        window_id=win1.id,
        matched_activity_id=pub_act.id,
        is_valid=True,
        verification_mode=VerificationMode.VOLUNTEER_VERIFIED,
    )
    db_session.add(chk1)
    await db_session.flush()
    assert chk1.id
    db_session.add(
        VolunteerScanLog(
            session_volunteer_id=vol1.id,
            attendance_check_id=chk1.id,
            window_id=win1.id,
            scanned_student_id=r1_stu.id,
            scanned_at=now - timedelta(minutes=5),
            token_interval=1,
        )
    )
    await db_session.flush()

    # --- 1. GET /ai-tools/v2/users/{user_id}/context ---
    ctx_tok = _mint_ai_jwt(ai_priv, scope="users:context")

    # Missing X-Campusly-Actor-Id -> 400 actor_required; mismatched actor -> 403 permission_denied
    r_ctx_no_actor = await client.get(
        f"/ai-tools/v2/users/{pres.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}"},
    )
    assert r_ctx_no_actor.status_code == 400
    assert r_ctx_no_actor.json()["error"] == "actor_required"
    assert r_ctx_no_actor.headers.get("cache-control") == "no-store"

    r_ctx_mismatch = await client.get(
        f"/ai-tools/v2/users/{pres.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": vp.id},
    )
    assert r_ctx_mismatch.status_code == 403
    assert r_ctx_mismatch.json()["error"] == "permission_denied"
    assert r_ctx_mismatch.headers.get("cache-control") == "no-store"

    r_ctx = await client.get(
        f"/ai-tools/v2/users/{pres.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_ctx.status_code == 200, r_ctx.text
    assert r_ctx.headers.get("cache-control") == "no-store"
    ctx = r_ctx.json()
    assert ctx["eligible"] is True
    assert ctx["is_admin"] is False
    assert ctx["default_timezone"] == "Asia/Shanghai"
    assert len(ctx["organizations"]) == 1
    assert ctx["organizations"][0]["org_id"] == org_a.id
    assert len(ctx["organizations"][0]["powers"]) == 12
    assert ctx["organizations"][0]["can_manage_members"] is True
    assert ctx["organizations"][0]["can_manage_acting_presidents"] is True
    assert ctx["organizations"][0]["powers"] == sorted(ctx["organizations"][0]["powers"])

    # VP is ineligible
    r_vp_ctx = await client.get(
        f"/ai-tools/v2/users/{vp.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": vp.id},
    )
    assert r_vp_ctx.status_code == 200
    assert r_vp_ctx.json()["eligible"] is False
    assert r_vp_ctx.json()["organizations"] == []

    # Unknown / inactive user returns 404
    r_ghost = await client.get(
        f"/ai-tools/v2/users/{ghost.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": ghost.id},
    )
    assert r_ghost.status_code == 404

    # --- 2. Missing X-Campusly-Actor-Id -> 400 actor_required; VP -> 403 permission_denied ---
    read_tok = _mint_ai_jwt(ai_priv, scope="activities:manage_read")
    r_no_actor = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/activities",
        headers={"Authorization": f"Bearer {read_tok}"},
    )
    assert r_no_actor.status_code == 400
    assert r_no_actor.json()["error"] == "actor_required"
    assert r_no_actor.headers.get("cache-control") == "no-store"

    r_vp_denied = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/activities",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": vp.id},
    )
    assert r_vp_denied.status_code == 403
    assert r_vp_denied.json()["error"] == "permission_denied"

    # --- 3. GET /ai-tools/v2/orgs/{org_id}/activities ---
    r_list = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/activities",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_list.status_code == 200, r_list.text
    act_map = {item["id"]: item for item in r_list.json()["activities"]}
    assert set(act_map.keys()) == {pub_act.id, draft_act.id, team_act.id}
    assert act_map[team_act.id]["registration_mode"] == "TEAM"
    assert act_map[pub_act.id]["registered_count"] == 2

    # Fuzzy search & status filter
    r_q = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/activities",
        params={"q": "Draft Hackathon", "statuses": "DRAFT"},
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_q.status_code == 200
    assert [a["id"] for a in r_q.json()["activities"]] == [draft_act.id]

    # --- 4. GET /ai-tools/v2/activities/{activity_id} ---
    r_detail = await client.get(
        f"/ai-tools/v2/activities/{pub_act.id}",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_detail.status_code == 200, r_detail.text
    detail = r_detail.json()
    assert detail["version"].startswith("act-") and len(detail["version"]) == 20
    assert detail["registered_count"] == 2
    assert detail["waitlist_count"] == 1
    assert detail["reviewer_emails"] == ["reviewer@nuist.edu.cn"]
    assert detail["sessions"][0]["window_count"] == 1
    assert detail["sessions"][0]["volunteer_count"] == 1

    # Foreign org activity returns 403 permission_denied
    r_foreign = await client.get(
        f"/ai-tools/v2/activities/{foreign_act.id}",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_foreign.status_code == 403
    assert r_foreign.json()["error"] == "permission_denied"

    # --- 5. GET /ai-tools/v2/activities/{id}/attendance-report & org report ---
    att_tok = _mint_ai_jwt(ai_priv, scope="attendance:read")
    r_att = await client.get(
        f"/ai-tools/v2/activities/{pub_act.id}/attendance-report",
        params={"include_unscanned_window_id": win1.id},
        headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_att.status_code == 200, r_att.text
    att = r_att.json()
    assert att["total_registered"] == 2
    assert len(att["sessions"]) == 1
    s_rep = att["sessions"][0]
    assert s_rep["completion_stats"] == {
        "completed_all": 1,
        "completed_partial": 0,
        "completed_none": 1,
    }
    assert s_rep["windows"][0]["total_scanned"] == 1
    assert s_rep["windows"][0]["scan_percentage"] == 50.0
    assert s_rep["windows"][0]["is_active"] is True
    assert s_rep["volunteers"][0]["university_id"] == "STU-2023-0012"
    assert s_rep["volunteers"][0]["is_on_shift"] is True
    assert s_rep["volunteers"][0]["total_scans"] == 1
    assert len(att["unscanned_students"]) == 1
    assert att["unscanned_students"][0]["student_number"] == "STU-2022-0104"

    # Org report requires at least one filter (422)
    r_org_att_422 = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/attendance-report",
        headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_org_att_422.status_code == 422

    # Org report by session_date
    r_org_att = await client.get(
        f"/ai-tools/v2/orgs/{org_a.id}/attendance-report",
        params={"session_date": today_start.date().isoformat()},
        headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_org_att.status_code == 200, r_org_att.text
    assert [r["activity_id"] for r in r_org_att.json()["reports"]] == [pub_act.id]

    # --- 6. GET /ai-tools/v2/students/search ---
    stu_tok = _mint_ai_jwt(ai_priv, scope="students:search")
    r_stu = await client.get(
        "/ai-tools/v2/students/search",
        params={"q": "Rahim", "limit": 10},
        headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_stu.status_code == 200, r_stu.text
    s_data = r_stu.json()
    assert s_data["total"] == 2  # inactive ghost excluded!
    assert {r["university_id"] for r in s_data["results"]} == {
        "STU-2023-0012",
        "STU-2022-0104",
    }

    # --- 7. POST /ai-tools/v2/proposals/validate (strictly read-only + extra="forbid") ---
    val_tok = _mint_ai_jwt(ai_priv, scope="proposals:validate")

    # 7a. extra="forbid" rejects unknown field (422)
    r_val_extra = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "create_activity_bundle",
                    "title": "Bad Extra",
                    "activity_type": "WORKSHOP",
                    "team_size_min": 3,
                }
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_extra.status_code == 422

    # 7b. create_activity_bundle without sessions -> valid=True, allowed_variants=["draft"] + publish_blockers
    r_val_draft = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "create_activity_bundle",
                    "title": "Draft Only Seminar",
                    "activity_type": "SEMINAR",
                    "sessions": [],
                }
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_draft.status_code == 200, r_val_draft.text
    vd = r_val_draft.json()
    assert vd["valid"] is True
    assert vd["allowed_variants"] == ["draft"]
    assert len(vd["publish_blockers"]) == 1

    # 7c. create_activity_bundle with session -> allowed_variants=["publish", "draft"]
    r_val_pub = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "create_activity_bundle",
                    "title": "Ready Workshop",
                    "activity_type": "WORKSHOP",
                    "sessions": [
                        {
                            "session_date": future_start.date().isoformat(),
                            "start_time": future_start.isoformat(),
                            "end_time": future_end.isoformat(),
                            "location": "Hall B201",
                        }
                    ],
                }
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_pub.status_code == 200
    assert r_val_pub.json()["valid"] is True
    assert r_val_pub.json()["allowed_variants"] == ["publish", "draft"]
    assert r_val_pub.json()["publish_blockers"] == []

    # 7d. Bundled overlapping attendance window + volunteer assignment catches window_overlap AND hydrates student!
    r_val_overlap = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "create_attendance_window",
                    "activity_id": pub_act.id,
                    "session_id": s_today.id,
                    "attendance_mode": "VOLUNTEER",
                    "is_live": False,
                    "opens_at": (now - timedelta(minutes=5)).isoformat(),
                    "closes_at": (now + timedelta(minutes=15)).isoformat(),
                },
                {
                    "type": "assign_session_volunteers",
                    "activity_id": pub_act.id,
                    "session_id": s_today.id,
                    "student_ids": [r1_stu.id, r2_stu.id],
                },
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_overlap.status_code == 200, r_val_overlap.text
    vo = r_val_overlap.json()
    assert vo["valid"] is False
    assert vo["allowed_variants"] == []
    assert vo["errors"][0]["code"] == "window_overlap"
    assert len(vo["hydrated_entities"]["students"]) == 2
    assert len(vo["warnings"]) == 1  # r1_stu already assigned

    # 7e. Pure attendance/volunteer proposal omits `expected_versions` (no spurious staleness!)
    r_val_vol = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "assign_session_volunteers",
                    "activity_id": pub_act.id,
                    "session_id": s_today.id,
                    "student_ids": [r2_stu.id],
                }
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_vol.status_code == 200, r_val_vol.text
    assert r_val_vol.json()["valid"] is True
    assert r_val_vol.json()["expected_versions"] == {}

    # 7f. Extending a window beyond session_end + 1h fails validation cleanly
    r_val_ext_oob = await client.post(
        "/ai-tools/v2/proposals/validate",
        json={
            "org_id": org_a.id,
            "actions": [
                {
                    "type": "extend_attendance_window",
                    "activity_id": pub_act.id,
                    "window_id": win1.id,
                    "additional_minutes": 120,
                },
                {
                    "type": "extend_attendance_window",
                    "activity_id": pub_act.id,
                    "window_id": win1.id,
                    "additional_minutes": 120,
                },
                {
                    "type": "extend_attendance_window",
                    "activity_id": pub_act.id,
                    "window_id": win1.id,
                    "additional_minutes": 120,
                },
            ],
        },
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_val_ext_oob.status_code == 200
    assert r_val_ext_oob.json()["valid"] is False
    assert r_val_ext_oob.json()["errors"][0]["code"] == "window_outside_session"

    # 7g. Student search safely escapes trailing backslash & SQL LIKE wildcards (no 500)
    for special_q in ("a\\", "%_", "%%"):
        r_esc = await client.get(
            "/ai-tools/v2/students/search",
            params={"q": special_q, "limit": 5},
            headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": pres.id},
        )
        assert r_esc.status_code == 200, f"Query {special_q!r} failed: {r_esc.text}"
        assert r_esc.json()["total"] == 0

    # 7h. Cancelled activity rejected across update_session, delete_session, extend_window, assign_volunteers
    cancelled_act = Activity(
        org_id=org_a.id,
        created_by=pres.id,
        title="Cancelled Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.CANCELLED,
        start_date=future_start,
        end_date=future_end,
    )
    db_session.add(cancelled_act)
    await db_session.flush()
    assert cancelled_act.id
    cancelled_sess = ActivitySession(
        activity_id=cancelled_act.id,
        session_number=1,
        session_date=future_start.date(),
        start_time=future_start,
        end_time=future_end,
        location="Room X",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(cancelled_sess)
    await db_session.flush()
    assert cancelled_sess.id
    cancelled_win = AttendanceWindow(
        session_id=cancelled_sess.id,
        window_number=1,
        qr_token="qr-cancelled-1",
        opens_at=future_start,
        closes_at=future_start + timedelta(minutes=30),
        is_active=True,
        attendance_mode=AttendanceMode.VOLUNTEER,
    )
    db_session.add(cancelled_win)
    await db_session.flush()
    assert cancelled_win.id
    c_ver = (
        await client.get(
            f"/ai-tools/v2/activities/{cancelled_act.id}",
            headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres.id},
        )
    ).json()["version"]

    for bad_action in (
        {
            "type": "update_session",
            "activity_id": cancelled_act.id,
            "session_id": cancelled_sess.id,
            "expected_version": c_ver,
            "session": {
                "session_date": future_start.date().isoformat(),
                "start_time": future_start.isoformat(),
                "end_time": future_end.isoformat(),
                "location": "Room Y",
            },
        },
        {
            "type": "delete_session",
            "activity_id": cancelled_act.id,
            "session_id": cancelled_sess.id,
            "expected_version": c_ver,
        },
        {
            "type": "extend_attendance_window",
            "activity_id": cancelled_act.id,
            "window_id": cancelled_win.id,
            "additional_minutes": 10,
        },
        {
            "type": "assign_session_volunteers",
            "activity_id": cancelled_act.id,
            "session_id": cancelled_sess.id,
            "student_ids": [r2_stu.id],
        },
    ):
        r_bad = await client.post(
            "/ai-tools/v2/proposals/validate",
            json={"org_id": org_a.id, "actions": [bad_action]},
            headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres.id},
        )
        assert r_bad.status_code == 200, r_bad.text
        assert r_bad.json()["valid"] is False
        assert r_bad.json()["errors"][0]["code"] == "activity_not_editable"
