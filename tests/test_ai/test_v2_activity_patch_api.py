"""Real-PostgreSQL tests for new `PATCH /api/activities/{activity_id}` endpoint."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import get_optional_ai_client, init_ai_runtime, reset_ai_runtime
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import reset_messaging_runtime
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import MessagingGroup, MessagingGroupActivity
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.user import User
from tests.test_ai.test_m4_draft_recheck_sweep import M4FakeAIEngine


async def _mk_student(db_session: AsyncSession, name: str) -> tuple[User, Student]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name=name,
        user_type=UserType.STUDENT,
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    stu = Student(
        user_id=uid,
        student_id=f"STU-{uid[:8]}",
        department=Department.CST,
        year=2,
    )
    db_session.add(stu)
    await db_session.flush()
    return user, stu


async def test_patch_draft_activity_full_config_validation_and_permissions(client, db_session):
    org = Organization(name="CESS", is_active=True)
    other_org = Organization(name="Other Club", is_active=True)
    db_session.add_all([org, other_org])
    await db_session.flush()
    assert org.id and other_org.id

    pres, pres_stu = await _mk_student(db_session, "President Alice")
    vp, vp_stu = await _mk_student(db_session, "VP Bob")
    other_pres, other_stu = await _mk_student(db_session, "Other Pres")
    assert pres_stu.id and vp_stu.id and other_stu.id

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=vp_stu.id,
                org_id=org.id,
                role=OrgRole.VICE_PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=other_stu.id,
                org_id=other_org.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
        ]
    )
    now = datetime.now(timezone.utc)
    draft = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Initial Draft",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
        entry_mode=ActivityEntryMode.REGISTERED,
    )
    team_draft = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Team Draft",
        type=ActivityType.COMPETITION,
        status=ActivityStatus.DRAFT,
        registration_mode="TEAM",
        team_size_min=2,
        team_size_max=4,
        team_grace_seconds=1800,
    )
    db_session.add_all([draft, team_draft])
    await db_session.flush()
    assert draft.id and team_draft.id

    sess_start = now + timedelta(days=5)
    sess_end = sess_start + timedelta(hours=3)
    db_session.add(
        ActivitySession(
            activity_id=draft.id,
            session_number=1,
            session_date=sess_start.date(),
            start_time=sess_start,
            end_time=sess_end,
            location="Room B201",
            status=SessionStatus.SCHEDULED,
        )
    )
    await db_session.flush()

    pres_headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}
    vp_headers = {"Authorization": f"Bearer {create_access_token({'sub': vp.id})}"}
    other_headers = {"Authorization": f"Bearer {create_access_token({'sub': other_pres.id})}"}

    # 1. VP and foreign-org president are denied (403)
    for bad_headers in (vp_headers, other_headers):
        r = await client.patch(
            f"/api/activities/{draft.id}",
            json={"title": "Hacked Title"},
            headers=bad_headers,
        )
        assert r.status_code == 403

    # 2. extra="forbid" rejects team fields & unknown fields (422)
    r_extra = await client.patch(
        f"/api/activities/{draft.id}",
        json={"title": "New Title", "team_size_min": 2},
        headers=pres_headers,
    )
    assert r_extra.status_code == 422

    # 3. Empty patch rejected (422)
    r_empty = await client.patch(f"/api/activities/{draft.id}", json={}, headers=pres_headers)
    assert r_empty.status_code == 422

    # 4. TEAM-mode activity rejected (400 team_mode_unsupported)
    r_team = await client.patch(
        f"/api/activities/{team_draft.id}",
        json={"title": "Edit Team"},
        headers=pres_headers,
    )
    assert r_team.status_code == 400
    assert r_team.json()["details"]["code"] == "team_mode_unsupported"

    # 5. Full valid DRAFT edit including questionnaire, reviewer_emails, capacity, waitlist, competition platform
    reg_open = now + timedelta(hours=1)
    reg_close = now + timedelta(days=3)
    r_ok = await client.patch(
        f"/api/activities/{draft.id}",
        json={
            "title": "Python Mastery Workshop",
            "description": "Hands-on Python 3.12",
            "category": "Technology",
            "type": "WORKSHOP",
            "max_participants": 60,
            "has_waitlist": True,
            "waitlist_max": 20,
            "registration_open": reg_open.isoformat(),
            "registration_close": reg_close.isoformat(),
            "required_platform_for_competition": "LEETCODE",
            "requires_approval": True,
            "reviewer_emails": ["Trainer@nuist.edu.cn"],
            "questionnaire_schema": {
                "questions": [
                    {
                        "id": "q1",
                        "type": "text",
                        "label": "Why join?",
                        "required": True,
                        "max_length": 300,
                    },
                    {
                        "id": "q2",
                        "type": "single_choice",
                        "label": "Track",
                        "required": True,
                        "options": ["Web", "AI", "Systems"],
                    },
                ]
            },
        },
        headers=pres_headers,
    )
    assert r_ok.status_code == 200, r_ok.text
    data = r_ok.json()
    assert data["title"] == "Python Mastery Workshop"
    assert data["type"] == "WORKSHOP"
    assert data["max_participants"] == 60
    assert data["has_waitlist"] is True
    assert data["waitlist_max"] == 20
    assert data["requires_approval"] is True
    assert data["reviewer_emails"] == ["trainer@nuist.edu.cn"]
    assert len(data["questionnaire_schema"]["questions"]) == 2
    # start_date / end_date auto-synced from session!
    assert data["start_date"] is not None
    assert data["end_date"] is not None

    # 6. Priority + requires_approval / questionnaire rejected (400)
    r_prio_conflict = await client.patch(
        f"/api/activities/{draft.id}",
        json={"priority_departments": ["CST", "AI"]},
        headers=pres_headers,
    )
    assert r_prio_conflict.status_code == 400

    # 7. Invalid questionnaire (single_choice with 1 option) rejected (422)
    r_bad_q = await client.patch(
        f"/api/activities/{draft.id}",
        json={
            "questionnaire_schema": {
                "questions": [
                    {"id": "q1", "type": "single_choice", "label": "Pick", "options": ["OnlyOne"]}
                ]
            }
        },
        headers=pres_headers,
    )
    assert r_bad_q.status_code == 422

    # 8. Switching to WALK_IN while registration fields are still populated rejected (400),
    #    succeeds when registration fields are cleared together
    r_walk_bad = await client.patch(
        f"/api/activities/{draft.id}",
        json={"entry_mode": "WALK_IN"},
        headers=pres_headers,
    )
    assert r_walk_bad.status_code == 400

    r_walk_ok = await client.patch(
        f"/api/activities/{draft.id}",
        json={
            "entry_mode": "WALK_IN",
            "max_participants": None,
            "has_waitlist": False,
            "waitlist_max": None,
            "registration_open": None,
            "registration_close": None,
            "required_platform_for_competition": None,
            "requires_approval": False,
            "questionnaire_schema": {},
            "reviewer_emails": [],
        },
        headers=pres_headers,
    )
    assert r_walk_ok.status_code == 200, r_walk_ok.text
    assert r_walk_ok.json()["entry_mode"] == "WALK_IN"


async def test_patch_published_activity_guardrails_cache_invalidation_and_recheck(
    client, db_session, fake_redis, monkeypatch
):
    msg_priv = Ed25519PrivateKey.generate()
    core_priv = Ed25519PrivateKey.generate()
    ai_priv = Ed25519PrivateKey.generate()

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_APP_ID", "campusly")
    monkeypatch.setattr(settings, "MESSAGING_TOKEN_ISSUER", "campusly-core-test")
    monkeypatch.setattr(settings, "MESSAGING_SERVICE_SUB", "cams-core")
    monkeypatch.setattr(settings, "MESSAGING_ENGINE_HTTP_URL", "http://engine.test")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_HTTP_URL", "http://engine.test")
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_WS_URL", "ws://engine.test/v1/ws")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-k1")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "AI_CORE_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(core_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_TOOLS_JWT_ISSUER", "campusly-ai")
    monkeypatch.setattr(settings, "AI_TOOLS_PUBLIC_KEYS_DIR", None)
    monkeypatch.setattr(
        settings,
        "AI_TOOLS_PUBLIC_KEYS_JSON",
        json.dumps({"ai-k1": serialize_public_key_spki_pem(ai_priv).decode("utf-8")}),
    )
    reset_messaging_runtime()
    reset_ai_runtime()

    fake_ai = M4FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-k1",
        issuer="campusly-core",
    )
    minter, _, _ = init_ai_runtime(settings)
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle))
    ai_client = AIEngineClient(
        base_url="http://ai-engine.test",
        minter=minter,
        http_client=mock_http,
    )
    app.dependency_overrides[get_optional_ai_client] = lambda: ai_client

    try:
        org = Organization(name="AI Society", is_active=True)
        db_session.add(org)
        await db_session.flush()
        assert org.id

        pres, pres_stu = await _mk_student(db_session, "Pres Live")
        s1, stu1 = await _mk_student(db_session, "Student One")
        s2, stu2 = await _mk_student(db_session, "Student Two")
        s3, stu3 = await _mk_student(db_session, "Waitlisted Three")
        assert pres_stu.id and stu1.id and stu2.id and stu3.id

        db_session.add(
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            )
        )
        now = datetime.now(timezone.utc)
        pub = Activity(
            org_id=org.id,
            created_by=pres.id,
            title="Live AI Summit",
            type=ActivityType.SEMINAR,
            status=ActivityStatus.PUBLISHED,
            entry_mode=ActivityEntryMode.REGISTERED,
            max_participants=2,
            has_waitlist=True,
            waitlist_max=5,
            registration_open=now - timedelta(hours=2),
            registration_close=now + timedelta(days=2),
            published_at=now - timedelta(hours=2),
        )
        completed = Activity(
            org_id=org.id,
            created_by=pres.id,
            title="Past Event",
            type=ActivityType.GENERAL,
            status=ActivityStatus.COMPLETED,
        )
        db_session.add_all([pub, completed])
        await db_session.flush()
        assert pub.id and completed.id

        sess_start = now + timedelta(days=5)
        db_session.add(
            ActivitySession(
                activity_id=pub.id,
                session_number=1,
                session_date=sess_start.date(),
                start_time=sess_start,
                end_time=sess_start + timedelta(hours=2),
                location="Hall A",
                status=SessionStatus.SCHEDULED,
            )
        )
        # 2 active registrations + 1 waitlisted student
        db_session.add_all(
            [
                ActivityRegistration(
                    activity_id=pub.id,
                    student_id=stu1.id,
                    status=RegistrationStatus.REGISTERED,
                ),
                ActivityRegistration(
                    activity_id=pub.id,
                    student_id=stu2.id,
                    status=RegistrationStatus.REGISTERED,
                ),
                RegistrationWaitlist(
                    activity_id=pub.id,
                    student_id=stu3.id,
                    status=WaitlistStatus.WAITING,
                ),
            ]
        )
        # Link an assistant-enabled group so conflict re-check triggers!
        gid = uuid.uuid4()
        db_session.add(
            MessagingGroup(
                id=gid,
                conversation_id=uuid.uuid4(),
                creator_user_id=pres.id,
                client_key="ck-pub-live",
                engine_client_key=f"grp-{gid.hex}",
                name="Live Summit Chat",
                description="",
                provision_body={},
                status="active",
                org_id=org.id,
                assistant_enabled=True,
                agent_sub=f"org-{org.id}-assistant",
            )
        )
        await db_session.flush()
        db_session.add(MessagingGroupActivity(group_id=gid, activity_id=pub.id))
        await db_session.flush()

        # Pre-populate Redis keys (including live in-flight registration receipt!) to confirm
        # details/warmed invalidation + in-place `:config` refresh WITHOUT wiping `:participants`.
        await fake_redis.set(f"activity:{pub.id}:details", '{"title":"stale"}')
        await fake_redis.set(f"activity:{pub.id}:warmed", "1")
        await fake_redis.hset(f"activity:{pub.id}:config", mapping={"max_participants": "2"})
        in_flight_receipt = json.dumps({"status": "REGISTERED", "ticket_number": 9, "ts": 12345})
        await fake_redis.hset(f"activity:{pub.id}:participants", "999", in_flight_receipt)
        await fake_redis.set(f"activity:{pub.id}:count", "3")
        await fake_redis.set(f"activity:{pub.id}:ticket_seq", "9")

        headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}

        # Blocked unsafe live edits (400)
        for bad_body in (
            {"type": "WORKSHOP"},
            {"entry_mode": "WALK_IN"},
            {"max_participants": 1},  # below 2 active registrations
            {"has_waitlist": False},  # 1 student waiting
            {"waitlist_max": 0},  # schema > 0 -> 422 (checked separately)
            {"requires_approval": True},
            {"priority_departments": ["CST"]},
            {"required_platform_for_competition": "HACKERRANK"},  # registrations exist
            {"registration_close": (now - timedelta(hours=1)).isoformat()},  # past
        ):
            r = await client.patch(f"/api/activities/{pub.id}", json=bad_body, headers=headers)
            expected = 422 if bad_body == {"waitlist_max": 0} else 400
            assert r.status_code == expected, f"Expected {expected} for {bad_body}, got {r.status_code}: {r.text}"

        # Completed activity blocked (400)
        r_comp = await client.patch(
            f"/api/activities/{completed.id}",
            json={"title": "Cannot Edit Completed"},
            headers=headers,
        )
        assert r_comp.status_code == 400
        assert r_comp.json()["details"]["code"] == "activity_not_editable"

        # Safe live edit succeeds, invalidates Redis cache, and fires conflict re-check!
        new_close = now + timedelta(days=3)
        r_ok = await client.patch(
            f"/api/activities/{pub.id}",
            json={
                "title": "Live AI Summit — Extended",
                "max_participants": 50,
                "registration_close": new_close.isoformat(),
                "reviewer_emails": ["lead@nuist.edu.cn"],
            },
            headers=headers,
        )
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["title"] == "Live AI Summit — Extended"
        assert r_ok.json()["max_participants"] == 50

        # Redis cache invalidated (`details`/`warmed`) + `:config` refreshed in-place WITHOUT
        # wiping live `:participants`, `:count`, or `:ticket_seq`!
        assert await fake_redis.get(f"activity:{pub.id}:details") is None
        assert await fake_redis.get(f"activity:{pub.id}:warmed") is None
        cfg = await fake_redis.hgetall(f"activity:{pub.id}:config")
        assert cfg["max_participants"] == "50"
        assert await fake_redis.hget(f"activity:{pub.id}:participants", "999") == in_flight_receipt
        assert await fake_redis.get(f"activity:{pub.id}:count") == "3"
        assert await fake_redis.get(f"activity:{pub.id}:ticket_seq") == "9"

        # V1 conflict re-check fired!
        assert len(fake_ai.recheck_requests) == 1
        rec = fake_ai.recheck_requests[0]
        assert rec["activity_id"] == pub.id
        assert rec["body"]["reason"] == "activity_updated"
        assert rec["body"]["group_ids"] == [str(gid)]
    finally:
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await mock_http.aclose()
        reset_ai_runtime()
        reset_messaging_runtime()


async def test_patch_legacy_questionnaire_compat_and_live_priority_scheduler(
    client, db_session, fake_redis, monkeypatch
):
    from app.api.endpoints import activities as activities_ep

    org = Organization(name="Legacy Org", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_student(db_session, "Legacy Pres")
    assert pres_stu.id
    db_session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    now = datetime.now(timezone.utc)
    sess_start = now + timedelta(days=5)

    # 1. Existing pre-V2 activity with legacy questionnaire keys (e.g. `text` instead of `label`/`type`)
    legacy_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Legacy Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
        entry_mode=ActivityEntryMode.REGISTERED,
        requires_approval=True,
        questionnaire_schema={"questions": [{"id": "q1", "text": "Internal legacy rubric"}]},
        registration_open=now - timedelta(hours=1),
        registration_close=now + timedelta(days=2),
        published_at=now - timedelta(hours=1),
    )
    # 2. Pre-open published activity (future registration_open, 0 registrations) for priority toggling
    preopen_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Pre-Open Event",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.PUBLISHED,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_open=now + timedelta(hours=6),
        registration_close=now + timedelta(days=2),
        published_at=now,
    )
    db_session.add_all([legacy_act, preopen_act])
    await db_session.flush()
    assert legacy_act.id and preopen_act.id
    db_session.add_all(
        [
            ActivitySession(
                activity_id=legacy_act.id,
                session_number=1,
                session_date=sess_start.date(),
                start_time=sess_start,
                end_time=sess_start + timedelta(hours=2),
                location="Room 1",
                status=SessionStatus.SCHEDULED,
            ),
            ActivitySession(
                activity_id=preopen_act.id,
                session_number=1,
                session_date=sess_start.date(),
                start_time=sess_start,
                end_time=sess_start + timedelta(hours=2),
                location="Room 2",
                status=SessionStatus.SCHEDULED,
            ),
        ]
    )
    await db_session.flush()

    headers = {"Authorization": f"Bearer {create_access_token({'sub': pres.id})}"}

    # Unrelated PATCH on legacy activity MUST succeed (no invalid_questionnaire error!)
    r_leg_title = await client.patch(
        f"/api/activities/{legacy_act.id}",
        json={"title": "Legacy Workshop Renamed"},
        headers=headers,
    )
    assert r_leg_title.status_code == 200, r_leg_title.text
    assert r_leg_title.json()["title"] == "Legacy Workshop Renamed"

    # Attempting to overwrite questionnaire_schema post-open returns clean 400 (NOT 500 ValueError)
    r_leg_q = await client.patch(
        f"/api/activities/{legacy_act.id}",
        json={
            "questionnaire_schema": {
                "questions": [{"id": "q1", "type": "text", "label": "New", "required": True}]
            }
        },
        headers=headers,
    )
    assert r_leg_q.status_code == 400

    # Track scheduler calls when toggling priority & updating registration_close on pre-open live activity
    scheduled_prio: list[int] = []
    cancelled_prio: list[int] = []
    scheduled_block: list[int] = []
    monkeypatch.setattr(
        activities_ep,
        "schedule_priority_finalization",
        lambda aid, _dt: scheduled_prio.append(aid),
    )
    monkeypatch.setattr(
        activities_ep,
        "cancel_priority_finalization",
        lambda aid: cancelled_prio.append(aid),
    )
    monkeypatch.setattr(
        activities_ep,
        "schedule_block_consumption",
        lambda aid, _dt: scheduled_block.append(aid),
    )

    # Enable priority WITHOUT changing registration_close -> MUST schedule priority finalization!
    r_en = await client.patch(
        f"/api/activities/{preopen_act.id}",
        json={"priority_departments": ["CST"]},
        headers=headers,
    )
    assert r_en.status_code == 200, r_en.text
    assert scheduled_prio == [preopen_act.id]

    # Change registration_close -> reschedules both priority finalization and block consumption
    r_close = await client.patch(
        f"/api/activities/{preopen_act.id}",
        json={"registration_close": (now + timedelta(days=3)).isoformat()},
        headers=headers,
    )
    assert r_close.status_code == 200, r_close.text
    assert len(scheduled_prio) == 2
    assert scheduled_block == [preopen_act.id]

    # Disable priority -> MUST cancel priority finalization job!
    r_dis = await client.patch(
        f"/api/activities/{preopen_act.id}",
        json={"priority_departments": []},
        headers=headers,
    )
    assert r_dis.status_code == 200, r_dis.text
    assert cancelled_prio == [preopen_act.id]
