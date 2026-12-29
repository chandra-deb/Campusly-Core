"""Real-PostgreSQL tests for Launch Studio (V3.5):
- TEAM mode + multi-role related activities inside CreateActivityBundleAction
- PublishActivityAction TEAM lift + publish_children + post_publish_notice
- One-tap Launch & Announce two-phase boundary (draft vs publish, deterministic client_key,
  include_created_group, save_as_knowledge, partial delivery / TOCTOU non-manager)
- Safe narrowing ProposalDecisionOverrides + C7 content_hash preservation + C10 replay
- Enriched OrgGroupSummaryOut / HydratedGroupOut + first-group follow-up fix + V3-S1 chip
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from pydantic import ValidationError as PydanticValidationError
import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.activity_session_role import ActivitySessionRole
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    OrgRole,
    SessionStatus,
)
from app.models.messaging import AIApprovalReceipt, MessagingGroup, MessagingGroupActivity
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.schemas.ai_tools_v2 import (
    CreateActivityBundleAction,
    LaunchNoticeSpec,
    PostGroupNoticeAction,
    ProposalDecisionOverrides,
    ProposalDecisionRequest,
    PublishActivityAction,
    RelatedRoleSpec,
    ScheduleActionAction,
    ValidateProposalInput,
    compute_activity_version,
)
from tests.test_ai.test_ai_tools_api import _mint_ai_jwt
from tests.test_ai.test_v3_m2_command_center import (
    _seed_org_group,
    _seed_user_student,
    _user_headers,
    v3m2_env,  # noqa: F401 - pytest fixture
)


def test_launch_studio_schema_validation_and_guards() -> None:
    """Verify strict schema validation for TEAM, related_roles, LaunchNoticeSpec, 25-group cap, and overrides."""
    now = datetime.now(timezone.utc)
    s1_start = now + timedelta(days=5, hours=2)
    s1_end = s1_start + timedelta(hours=3)
    s2_start = now + timedelta(days=6, hours=2)
    s2_end = s2_start + timedelta(hours=3)
    cid1 = str(uuid.uuid4())

    # Valid TEAM Host + INDIVIDUAL Audience + WALK_IN Judges + LaunchNoticeSpec
    bundle = CreateActivityBundleAction.model_validate(
        {
            "type": "create_activity_bundle",
            "title": "Spring Debate Cup",
            "activity_type": "COMPETITION",
            "registration_mode": "TEAM",
            "team_size_min": 4,
            "team_size_max": 4,
            "max_teams": 8,
            "registration_open": (now + timedelta(hours=1)).isoformat(),
            "registration_close": (s1_start - timedelta(hours=2)).isoformat(),
            "sessions": [
                {
                    "session_date": s1_start.date().isoformat(),
                    "start_time": s1_start.isoformat(),
                    "end_time": s1_end.isoformat(),
                    "location": "Auditorium A",
                },
                {
                    "session_date": s2_start.date().isoformat(),
                    "start_time": s2_start.isoformat(),
                    "end_time": s2_end.isoformat(),
                    "location": "Auditorium A",
                },
            ],
            "related_roles": [
                {
                    "role_label": "Audience",
                    "registration_mode": "INDIVIDUAL",
                    "max_participants": 60,
                    "has_waitlist": True,
                    "waitlist_max": 20,
                },
                {
                    "role_label": "Judges",
                    "entry_mode": "WALK_IN",
                    "eligible_session_numbers": [2],
                },
            ],
            "post_publish_notice": {
                "conversation_ids": [cid1],
                "title": "Debate Cup Registration Open",
                "text": "Sign up your 4-person team or grab one of 60 audience seats!",
                "include_created_group": True,
            },
        }
    )
    assert bundle.role_label == "Participant"  # defaulted automatically when related_roles non-empty
    assert bundle.publish_children is True
    assert len(bundle.related_roles) == 2

    # Duplicate role_label case-insensitively rejected
    with pytest.raises(PydanticValidationError, match="Duplicate role_label"):
        CreateActivityBundleAction.model_validate(
            {
                "type": "create_activity_bundle",
                "title": "Dup Role Test",
                "activity_type": "GENERAL",
                "role_label": "Competitors",
                "related_roles": [{"role_label": "competitors"}],
            }
        )

    # More than one WALK_IN across cluster rejected
    with pytest.raises(PydanticValidationError, match="WALK_IN"):
        CreateActivityBundleAction.model_validate(
            {
                "type": "create_activity_bundle",
                "title": "Two Walkins",
                "activity_type": "GENERAL",
                "entry_mode": "WALK_IN",
                "related_roles": [{"role_label": "Spectator", "entry_mode": "WALK_IN"}],
            }
        )

    # eligible_session_numbers out of bounds rejected
    with pytest.raises(PydanticValidationError, match="eligible_session_numbers"):
        CreateActivityBundleAction.model_validate(
            {
                "type": "create_activity_bundle",
                "title": "Bad Session Ref",
                "activity_type": "GENERAL",
                "sessions": [
                    {
                        "session_date": s1_start.date().isoformat(),
                        "start_time": s1_start.isoformat(),
                        "end_time": s1_end.isoformat(),
                    }
                ],
                "related_roles": [
                    {"role_label": "Audience", "eligible_session_numbers": [2]}
                ],
            }
        )

    # TEAM rejects missing min/max, individual limits, or walk-in
    with pytest.raises(PydanticValidationError):
        CreateActivityBundleAction.model_validate(
            {
                "type": "create_activity_bundle",
                "title": "Team Missing Size",
                "activity_type": "COMPETITION",
                "registration_mode": "TEAM",
            }
        )
    with pytest.raises(PydanticValidationError):
        RelatedRoleSpec.model_validate(
            {
                "role_label": "Team",
                "registration_mode": "TEAM",
                "team_size_min": 2,
                "team_size_max": 4,
                "max_participants": 20,
            }
        )

    # include_created_group requires create_group=true
    with pytest.raises(PydanticValidationError, match="include_created_group"):
        CreateActivityBundleAction.model_validate(
            {
                "type": "create_activity_bundle",
                "title": "No Group Notice",
                "activity_type": "GENERAL",
                "create_group": False,
                "post_publish_notice": {
                    "conversation_ids": [cid1],
                    "text": "Hello",
                    "include_created_group": True,
                },
            }
        )

    # PostGroupNoticeAction raised max 10 -> 25 (25 ok, 26 rejected)
    cids_25 = [str(uuid.uuid4()) for _ in range(25)]
    n25 = PostGroupNoticeAction(type="post_group_notice", conversation_ids=cids_25, text="Hi all")
    assert len(n25.conversation_ids) == 25
    with pytest.raises(PydanticValidationError):
        PostGroupNoticeAction(
            type="post_group_notice",
            conversation_ids=[*cids_25, str(uuid.uuid4())],
            text="Too many",
        )

    # LaunchNoticeSpec normalizes blank-only title to None and forbids knowledge_* when save_as_knowledge=False
    blank_title_notice = LaunchNoticeSpec(conversation_ids=[cid1], title="   ", text="Announcement")
    assert blank_title_notice.title is None
    with pytest.raises(PydanticValidationError):
        LaunchNoticeSpec(
            conversation_ids=[cid1],
            text="Announcement",
            save_as_knowledge=False,
            knowledge_topic="Topic",
        )

    # Scheduled publish_activity forbids post_publish_notice and publish_children=True
    with pytest.raises(PydanticValidationError, match="post_publish_notice"):
        ScheduleActionAction.model_validate(
            {
                "type": "schedule_action",
                "title": "Scheduled Launch",
                "trigger": {"type": "at_time", "run_at": (now + timedelta(hours=2)).isoformat()},
                "action": {
                    "type": "publish_activity",
                    "activity_id": 1,
                    "expected_version": "act-0123456789abcdef",
                    "post_publish_notice": {"conversation_ids": [cid1], "text": "Hi"},
                },
            }
        )
    with pytest.raises(PydanticValidationError, match="publish_children"):
        ScheduleActionAction.model_validate(
            {
                "type": "schedule_action",
                "title": "Scheduled Launch Children",
                "trigger": {"type": "at_time", "run_at": (now + timedelta(hours=2)).isoformat()},
                "action": {
                    "type": "publish_activity",
                    "activity_id": 1,
                    "expected_version": "act-0123456789abcdef",
                    "publish_children": True,
                },
            }
        )

    # questionnaire_questions always normalized to list matching AI Engine for C7 parity
    assert bundle.questionnaire_questions == []
    assert bundle.related_roles[0].questionnaire_questions == []

    # ProposalDecisionRequest forbids overrides on cancel and normalizes empty overrides to None
    req_empty = ProposalDecisionRequest(
        revision=1,
        decision="approve",
        variant="publish",
        overrides=ProposalDecisionOverrides(),
    )
    assert req_empty.overrides is None
    with pytest.raises(PydanticValidationError):
        ProposalDecisionRequest(
            revision=1,
            decision="cancel",
            overrides=ProposalDecisionOverrides(send_notice=False),
        )
    with pytest.raises(PydanticValidationError):
        ProposalDecisionOverrides.model_validate({"send_notice": "yes"})

    # ValidateProposalInput forbids >1 post_publish_notice in a bundle
    with pytest.raises(PydanticValidationError, match="post_publish_notice"):
        ValidateProposalInput.model_validate(
            {
                "org_id": 1,
                "actions": [
                    {
                        "type": "publish_activity",
                        "activity_id": 1,
                        "expected_version": "act-0123456789abcdef",
                        "post_publish_notice": {"conversation_ids": [cid1], "text": "One"},
                    },
                    {
                        "type": "publish_activity",
                        "activity_id": 2,
                        "expected_version": "act-fedcba9876543210",
                        "post_publish_notice": {"conversation_ids": [cid1], "text": "Two"},
                    },
                ],
            }
        )


@pytest.mark.asyncio
async def test_team_multi_role_launch_announce_and_detail_enrichment(
    client,
    db_session: AsyncSession,
    v3m2_env: dict[str, Any],  # noqa: F811
    monkeypatch,
) -> None:
    """End-to-end TEAM + multi-role CreateActivityBundleAction: dry-run, draft, publish + announce,
    deterministic client_key, include_created_group, save_as_knowledge, and enriched detail/list DTOs."""
    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 30)
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)

    fake_msg = v3m2_env["fake_msg"]
    fake_ai = v3m2_env["fake_ai"]
    ai_priv = v3m2_env["ai_priv"]

    pres_u, pres_s = await _seed_user_student(db_session, prefix="ls-pres", name="Debate Pres")
    assert pres_s is not None and pres_s.id is not None

    org = Organization(name="Debate Society", description="Campus Debate", is_active=True)
    other_org = Organization(name="Other Club", description="Other", is_active=True)
    db_session.add(org)
    db_session.add(other_org)
    await db_session.flush()
    assert org.id is not None and other_org.id is not None

    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=pres_s.id,
            role=OrgRole.PRESIDENT,
            is_acting=False,
            is_active=True,
        )
    )
    g_org = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres_u.id, name="Debate General", assistant_enabled=True
    )
    g_non_mgr = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres_u.id, name="Alumni Chat", assistant_enabled=True
    )
    g_other = await _seed_org_group(
        db_session, org_id=other_org.id, creator_id=pres_u.id, name="Other Secret", assistant_enabled=True
    )
    await db_session.commit()

    cid_org = str(g_org.conversation_id)
    cid_non_mgr = str(g_non_mgr.conversation_id)
    cid_other = str(g_other.conversation_id)
    fake_msg.seed_conversation(cid_org, members=[{"kind": "human", "sub": pres_u.id, "role": "manager"}])
    fake_msg.seed_conversation(cid_non_mgr, members=[{"kind": "human", "sub": pres_u.id, "role": "member"}])
    fake_msg.seed_conversation(cid_other, members=[{"kind": "human", "sub": pres_u.id, "role": "manager"}])

    now = datetime.now(timezone.utc)
    s1_start = (now + timedelta(days=4)).replace(microsecond=0)
    s1_end = s1_start + timedelta(hours=3)
    s2_start = s1_start + timedelta(days=1)
    s2_end = s2_start + timedelta(hours=3)

    def _bundle_action(notice_cids: list[str]) -> dict[str, Any]:
        return {
            "type": "create_activity_bundle",
            "title": "Spring Debate Cup",
            "activity_type": "COMPETITION",
            "description": "Annual inter-college debate.",
            "category": "Debate",
            "registration_mode": "TEAM",
            "role_label": "Participants",
            "team_size_min": 4,
            "team_size_max": 4,
            "max_teams": 8,
            "has_waitlist": True,
            "max_waitlisted_teams": 2,
            "registration_open": (now + timedelta(hours=1)).isoformat(),
            "registration_close": (s1_start - timedelta(hours=2)).isoformat(),
            "sessions": [
                {
                    "session_date": s1_start.date().isoformat(),
                    "start_time": s1_start.isoformat(),
                    "end_time": s1_end.isoformat(),
                    "location": "Main Hall",
                },
                {
                    "session_date": s2_start.date().isoformat(),
                    "start_time": s2_start.isoformat(),
                    "end_time": s2_end.isoformat(),
                    "location": "Main Hall",
                },
            ],
            "publish_children": True,
            "related_roles": [
                {
                    "role_label": "Audience",
                    "registration_mode": "INDIVIDUAL",
                    "max_participants": 60,
                    "has_waitlist": True,
                    "waitlist_max": 20,
                    "registration_open": (now + timedelta(hours=1)).isoformat(),
                    "registration_close": (s1_start - timedelta(hours=2)).isoformat(),
                },
                {
                    "role_label": "Judges",
                    "entry_mode": "WALK_IN",
                    "eligible_session_numbers": [2],
                },
            ],
            "create_group": True,
            "post_publish_notice": {
                "conversation_ids": notice_cids,
                "title": "Debate Cup Now Open",
                "text": "8 debate teams (4 per team) + 60 audience seats open now!",
                "save_as_knowledge": True,
                "knowledge_topic": "Spring Debate Cup",
                "include_created_group": True,
            },
        }

    # 1. Dry-run security check: cross-org group UUID -> 403 (zero leak)
    val_tok = _mint_ai_jwt(ai_priv, scope="proposals:validate")
    r_cross = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={"org_id": org.id, "actions": [_bundle_action([cid_other])]},
    )
    assert r_cross.status_code == 403

    # 2. Dry-run Phase B check: non-manager org group surfaces not_group_leader cleanly
    r_non_mgr = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={"org_id": org.id, "actions": [_bundle_action([cid_org, cid_non_mgr])]},
    )
    assert r_non_mgr.status_code == 200, r_non_mgr.text
    v_non_mgr = r_non_mgr.json()
    assert v_non_mgr["valid"] is False
    assert any(e["code"] == "not_group_leader" for e in v_non_mgr["errors"])

    # 3. Dry-run valid bundle (manager group only) -> valid=True, allowed_variants=["publish", "draft"]
    good_action = _bundle_action([cid_org])
    r_ok = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={"org_id": org.id, "actions": [good_action]},
    )
    assert r_ok.status_code == 200, r_ok.text
    v_ok = r_ok.json()
    assert v_ok["valid"] is True
    assert set(v_ok["allowed_variants"]) == {"publish", "draft"}
    assert len(v_ok["hydrated_entities"]["groups"]) == 1
    assert v_ok["hydrated_entities"]["groups"][0]["group_kind"] == "org"

    # 4. Execute variant="draft": creates Host + 2 child DRAFTs, NO group, NO notice!
    dm_cid = str(uuid.uuid4())
    pid_draft = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_draft,
        owner_user_id=pres_u.id,
        conversation_id=dm_cid,
        org_id=org.id,
        revision=1,
        actions=[good_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_draft = await client.post(
        f"/api/messaging/assistant/proposals/{pid_draft}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={"revision": 1, "decision": "approve", "variant": "draft"},
    )
    assert r_draft.status_code == 200, r_draft.text
    d_res = r_draft.json()["execution_result"]
    assert d_res["activity_status"] == "DRAFT"
    assert d_res["group_conversation_id"] is None
    assert d_res["delivered_groups"] == []
    assert len(d_res["created_role_activity_ids"]) == 2
    assert {r["role_label"]: r["status"] for r in d_res["created_role_activity_ids"]} == {
        "Audience": "DRAFT",
        "Judges": "DRAFT",
    }
    assert len(fake_msg.sent_messages) == 0

    # 5. Execute variant="publish": commits Host + 2 PUBLISHED children, creates group, sends notice to org + created group + saves knowledge!
    pid_pub = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_pub,
        owner_user_id=pres_u.id,
        conversation_id=dm_cid,
        org_id=org.id,
        revision=1,
        actions=[good_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_pub = await client.post(
        f"/api/messaging/assistant/proposals/{pid_pub}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={"revision": 1, "decision": "approve", "variant": "publish"},
    )
    assert r_pub.status_code == 200, r_pub.text
    p_res = r_pub.json()["execution_result"]
    host_id = p_res["activity_id"]
    assert host_id is not None
    assert p_res["activity_status"] == "PUBLISHED"
    assert p_res["group_conversation_id"] is not None
    created_cid = p_res["group_conversation_id"]
    assert {r["role_label"]: r["status"] for r in p_res["created_role_activity_ids"]} == {
        "Audience": "PUBLISHED",
        "Judges": "PUBLISHED",
    }
    assert len(p_res["delivered_groups"]) == 2
    assert {g["conversation_id"] for g in p_res["delivered_groups"]} == {cid_org, created_cid}
    assert p_res["failed_groups"] == []
    assert len(p_res["knowledge_item_ids"]) >= 1
    # Notice already sent -> only V3-S1 reminder follow-up chip!
    assert any("Schedule a 24h reminder" in s for s in p_res["follow_up_suggestions"])
    assert not any("Notify org groups" in s for s in p_res["follow_up_suggestions"])

    # Verify deterministic client_key on Messaging sends
    sent_cks = {m["client_key"] for m in fake_msg.sent_messages}
    assert f"launch-notice-{pid_pub}-r1-{cid_org}" in sent_cks
    assert f"launch-notice-{pid_pub}-r1-{created_cid}" in sent_cks

    # Verify DB state: Host TEAM grace defaulted to 30*60=1800, Judges restricted to session 2 via ActivitySessionRole!
    pres_uid = pres_u.id
    org_id_val = org.id
    db_session.expire_all()
    host_row = await db_session.get(Activity, host_id)
    assert host_row is not None
    assert host_row.registration_mode == "TEAM"
    assert host_row.team_grace_seconds == 1800
    assert host_row.role_label == "Participants"

    sessions = list(
        (
            await db_session.exec(
                select(ActivitySession)
                .where(ActivitySession.activity_id == host_id)
                .order_by(ActivitySession.session_number.asc())
            )
        ).all()
    )
    assert len(sessions) == 2
    assert sessions[0].applies_to_all_roles is False  # Judges excluded from session 1!
    assert sessions[1].applies_to_all_roles is True
    asr_rows = list(
        (
            await db_session.exec(
                select(ActivitySessionRole).where(ActivitySessionRole.session_id == sessions[0].id)
            )
        ).all()
    )
    role_ids_by_label = {r["role_label"]: r["activity_id"] for r in p_res["created_role_activity_ids"]}
    assert {r.activity_id for r in asr_rows} == {host_id, role_ids_by_label["Audience"]}

    # Verify OrganizerActivityDetailOut & OrgActivityListItemOut enrichment
    read_tok = _mint_ai_jwt(ai_priv, scope="activities:manage_read")
    r_det = await client.get(
        f"/ai-tools/v2/activities/{host_id}",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres_uid},
    )
    assert r_det.status_code == 200, r_det.text
    det = r_det.json()
    assert det["parent_activity_id"] is None
    assert det["role_label"] == "Participants"
    assert det["team_size_min"] == 4
    assert det["team_size_max"] == 4
    assert det["max_teams"] == 8
    assert det["max_waitlisted_teams"] == 2
    assert det["team_grace_seconds"] == 1800
    assert len(det["related_roles"]) == 2
    by_lbl = {rr["role_label"]: rr for rr in det["related_roles"]}
    assert by_lbl["Audience"]["max_participants"] == 60
    assert by_lbl["Audience"]["waitlist_max"] == 20
    assert by_lbl["Audience"]["eligible_session_numbers"] == [1, 2]
    assert by_lbl["Judges"]["entry_mode"] == "WALK_IN"
    assert by_lbl["Judges"]["eligible_session_numbers"] == [2]

    r_list = await client.get(
        f"/ai-tools/v2/orgs/{org_id_val}/activities",
        headers={"Authorization": f"Bearer {read_tok}", "X-Campusly-Actor-Id": pres_uid},
    )
    assert r_list.status_code == 200
    host_item = next(a for a in r_list.json()["activities"] if a["id"] == host_id)
    assert host_item["related_role_count"] == 2
    assert host_item["team_size_min"] == 4
    assert host_item["max_teams"] == 8


@pytest.mark.asyncio
async def test_overrides_c7_c10_partial_delivery_and_team_publish_action(
    client,
    db_session: AsyncSession,
    v3m2_env: dict[str, Any],  # noqa: F811
    monkeypatch,
) -> None:
    """Verify ProposalDecisionOverrides narrowing/tampering, C7 hash preservation, C10 replay,
    Phase 2 TOCTOU non-manager partial delivery, and PublishActivityAction TEAM lift + publish_children."""
    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 30)

    fake_msg = v3m2_env["fake_msg"]
    fake_ai = v3m2_env["fake_ai"]
    ai_priv = v3m2_env["ai_priv"]

    pres_u, pres_s = await _seed_user_student(db_session, prefix="ov-pres", name="Override Pres")
    assert pres_s is not None and pres_s.id is not None

    org = Organization(name="Hack Club", description="Hack", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id is not None

    db_session.add(
        OrganizationRole(
            org_id=org.id,
            student_id=pres_s.id,
            role=OrgRole.PRESIDENT,
            is_acting=False,
            is_active=True,
        )
    )
    g1 = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres_u.id, name="Group One", assistant_enabled=True
    )
    g2 = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres_u.id, name="Group Two", assistant_enabled=True
    )
    g3 = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres_u.id, name="Group Three", assistant_enabled=True
    )
    await db_session.commit()

    cid1, cid2, cid3 = str(g1.conversation_id), str(g2.conversation_id), str(g3.conversation_id)
    for c in (cid1, cid2, cid3):
        fake_msg.seed_conversation(c, members=[{"kind": "human", "sub": pres_u.id, "role": "manager"}])

    now = datetime.now(timezone.utc)
    s1_start = (now + timedelta(days=5)).replace(microsecond=0)
    s1_end = s1_start + timedelta(hours=3)
    dm_cid = str(uuid.uuid4())

    # Create TEAM Host DRAFT + INDIVIDUAL Child DRAFT directly to test PublishActivityAction
    host = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        title="Team Hack 2027",
        type=ActivityType.COMPETITION,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode="TEAM",
        role_label="Hackers",
        team_size_min=2,
        team_size_max=4,
        max_teams=10,
        team_grace_seconds=1800,
        registration_open=now + timedelta(hours=1),
        registration_close=s1_start - timedelta(hours=2),
        status=ActivityStatus.DRAFT,
    )
    db_session.add(host)
    await db_session.flush()
    assert host.id is not None

    sess = ActivitySession(
        activity_id=host.id,
        session_number=1,
        session_date=s1_start.date(),
        start_time=s1_start,
        end_time=s1_end,
        location="Lab 101",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess)
    child = Activity(
        org_id=org.id,
        created_by=pres_u.id,
        parent_activity_id=host.id,
        role_label="Mentors",
        title="Team Hack 2027",
        type=ActivityType.COMPETITION,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode="INDIVIDUAL",
        max_participants=15,
        status=ActivityStatus.DRAFT,
    )
    db_session.add(child)
    await db_session.commit()
    await db_session.refresh(host)
    await db_session.refresh(sess)
    await db_session.refresh(child)

    ver = compute_activity_version(host, [sess])
    val_tok = _mint_ai_jwt(ai_priv, scope="proposals:validate")

    # Verify PublishActivityAction lifts team_mode_unsupported, while UpdateActivityAction stays guarded!
    pub_action = {
        "type": "publish_activity",
        "activity_id": host.id,
        "expected_version": ver,
        "create_group": True,
        "publish_children": True,
        "post_publish_notice": {
            "conversation_ids": [cid1, cid2],
            "title": "Team Hack Live!",
            "text": "Form teams of 2-4 now.",
            "save_as_knowledge": False,
            "include_created_group": False,
        },
    }
    r_val_pub = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={"org_id": org.id, "actions": [pub_action]},
    )
    assert r_val_pub.status_code == 200
    assert r_val_pub.json()["valid"] is True

    # Phase A simulates child becoming PUBLISHED when host has publish_children=True
    child_ver = compute_activity_version(child, [sess])
    r_dup_child_pub = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "publish_activity",
                    "activity_id": host.id,
                    "expected_version": ver,
                    "publish_children": True,
                },
                {
                    "type": "publish_activity",
                    "activity_id": child.id,
                    "expected_version": child_ver,
                },
            ],
        },
    )
    assert r_dup_child_pub.status_code == 200
    assert r_dup_child_pub.json()["valid"] is False
    assert any(e["code"] == "activity_not_draft" for e in r_dup_child_pub.json()["errors"])

    r_val_upd = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {val_tok}", "X-Campusly-Actor-Id": pres_u.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "update_activity",
                    "activity_id": host.id,
                    "expected_version": ver,
                    "patch": {"title": "Renamed Team Hack"},
                }
            ],
        },
    )
    assert r_val_upd.status_code == 200
    assert any(e["code"] == "team_mode_unsupported" for e in r_val_upd.json()["errors"])

    # Seed proposal for PublishActivityAction
    pid_pub = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_pub,
        owner_user_id=pres_u.id,
        conversation_id=dm_cid,
        org_id=org.id,
        revision=1,
        actions=[pub_action],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )

    # 1. Tampering test: unknown UUID in selected_notice_conversation_ids -> 422 invalid_override + revert!
    r_tamper = await client.post(
        f"/api/messaging/assistant/proposals/{pid_pub}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "execute",
            "overrides": {"selected_notice_conversation_ids": [cid3]},
        },
    )
    assert r_tamper.status_code == 422, r_tamper.text
    assert r_tamper.json()["error"] == "invalid_override"
    # Proposal reverted cleanly to pending_approval (not burned!) and no receipt written
    assert fake_ai.proposals[pid_pub]["status"] == "pending_approval"
    db_receipt = (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == uuid.UUID(pid_pub))
        )
    ).first()
    assert db_receipt is None

    # 2. Simulate TOCTOU demotion in cid2 before approve, approve with overrides toggling save_as_knowledge=True
    fake_msg.set_member_role_direct(cid2, pres_u.id, "member")
    r_exec = await client.post(
        f"/api/messaging/assistant/proposals/{pid_pub}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "execute",
            "overrides": {
                "selected_notice_conversation_ids": [cid2, cid1],  # reversed order -> canonicalized!
                "save_as_knowledge": True,
                "create_group": False,
            },
        },
    )
    assert r_exec.status_code == 200, r_exec.text
    ex = r_exec.json()["execution_result"]
    assert ex["activity_status"] == "PUBLISHED"
    assert ex["group_conversation_id"] is None  # create_group override honored!
    assert len(ex["delivered_groups"]) == 1
    assert ex["delivered_groups"][0]["conversation_id"] == cid1
    assert ex["delivered_groups"][0]["knowledge_saved"] is True
    assert len(ex["failed_groups"]) == 1
    assert ex["failed_groups"][0]["conversation_id"] == cid2
    assert ex["failed_groups"][0]["error_code"] == "not_group_leader"
    assert ex["applied_overrides"]["selected_notice_conversation_ids"] == [cid1, cid2]
    assert ex["applied_overrides"]["save_as_knowledge"] is True
    assert ex["applied_overrides"]["create_group"] is False

    # Verify child was also published in DB
    pres_headers_ov = _user_headers(pres_u, pres_s)
    pres_uid_ov = pres_u.id
    org_id_ov = org.id
    child_id_ov = child.id
    db_session.expire_all()
    child_refreshed = await db_session.get(Activity, child_id_ov)
    assert child_refreshed is not None and child_refreshed.status == ActivityStatus.PUBLISHED

    # 3. C10 idempotent replay with SAME overrides (even reordered CIDs!) -> 200, ZERO duplicate messages!
    sent_before = len(fake_msg.sent_messages)
    r_replay_ok = await client.post(
        f"/api/messaging/assistant/proposals/{pid_pub}/decisions",
        headers=pres_headers_ov,
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "execute",
            "overrides": {
                "selected_notice_conversation_ids": [cid1, cid2],
                "save_as_knowledge": True,
                "create_group": False,
            },
        },
    )
    assert r_replay_ok.status_code == 200, r_replay_ok.text
    assert len(fake_msg.sent_messages) == sent_before

    # 4. C10 replay with DIFFERENT overrides -> 409 proposal_already_decided!
    r_replay_diff = await client.post(
        f"/api/messaging/assistant/proposals/{pid_pub}/decisions",
        headers=pres_headers_ov,
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "execute",
            "overrides": {"send_notice": False},
        },
    )
    assert r_replay_diff.status_code == 409, r_replay_diff.text
    assert r_replay_diff.json()["error"] == "proposal_already_decided"

    # 5. Proposal WITHOUT post_publish_notice rejects send_notice=True with 422 invalid_override + revert!
    no_notice_action = {
        "type": "create_activity_bundle",
        "title": "Simple Workshop",
        "activity_type": "WORKSHOP",
        "sessions": [
            {
                "session_date": s1_start.date().isoformat(),
                "start_time": s1_start.isoformat(),
                "end_time": s1_end.isoformat(),
            }
        ],
    }
    pid_no_notice = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_no_notice,
        owner_user_id=pres_uid_ov,
        conversation_id=dm_cid,
        org_id=org_id_ov,
        revision=1,
        actions=[no_notice_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_bad_enable = await client.post(
        f"/api/messaging/assistant/proposals/{pid_no_notice}/decisions",
        headers=pres_headers_ov,
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "publish",
            "overrides": {"send_notice": True},
        },
    )
    assert r_bad_enable.status_code == 422
    assert r_bad_enable.json()["error"] == "invalid_override"
    assert fake_ai.proposals[pid_no_notice]["status"] == "pending_approval"

    # 6. Standalone PostGroupNoticeAction with selected_notice_conversation_ids narrowing!
    pid_notice = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid_notice,
        owner_user_id=pres_uid_ov,
        conversation_id=dm_cid,
        org_id=org_id_ov,
        revision=1,
        actions=[
            {
                "type": "post_group_notice",
                "conversation_ids": [cid1, cid3],
                "title": "Quick Update",
                "text": "Doors open at 6pm.",
                "save_as_knowledge": False,
            }
        ],
        allowed_variants=["execute"],
        preferred_variant="execute",
    )
    r_notice_narrow = await client.post(
        f"/api/messaging/assistant/proposals/{pid_notice}/decisions",
        headers=pres_headers_ov,
        json={
            "revision": 1,
            "decision": "approve",
            "variant": "execute",
            "overrides": {"selected_notice_conversation_ids": [cid3]},
        },
    )
    assert r_notice_narrow.status_code == 200, r_notice_narrow.text
    nr = r_notice_narrow.json()["execution_result"]
    assert [g["conversation_id"] for g in nr["delivered_groups"]] == [cid3]
    assert nr["applied_overrides"]["selected_notice_conversation_ids"] == [cid3]


@pytest.mark.asyncio
async def test_group_enrichment_first_group_followup_and_scheduler_chip(
    client,
    db_session: AsyncSession,
    v3m2_env: dict[str, Any],  # noqa: F811
    monkeypatch,
) -> None:
    """Verify enriched OrgGroupSummaryOut (group_kind/activity_title/is_recent_activity_group/created_at),
    first-group follow-up fix when org has 0 existing groups, and V3-S1 reminder follow-up chip."""
    fake_msg = v3m2_env["fake_msg"]
    fake_ai = v3m2_env["fake_ai"]
    ai_priv = v3m2_env["ai_priv"]

    pres_u, pres_s = await _seed_user_student(db_session, prefix="grp-pres", name="Group Pres")
    assert pres_s is not None and pres_s.id is not None

    org_fresh = Organization(name="Brand New Club", description="Zero groups yet", is_active=True)
    org_rich = Organization(name="Rich Club", description="Multiple groups", is_active=True)
    db_session.add(org_fresh)
    db_session.add(org_rich)
    await db_session.flush()
    assert org_fresh.id is not None and org_rich.id is not None

    for oid in (org_fresh.id, org_rich.id):
        db_session.add(
            OrganizationRole(
                org_id=oid,
                student_id=pres_s.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            )
        )

    now = datetime.now(timezone.utc)
    act_live = Activity(
        org_id=org_rich.id,
        created_by=pres_u.id,
        title="Live AI Summit",
        type=ActivityType.SEMINAR,
        status=ActivityStatus.PUBLISHED,
        start_date=now + timedelta(days=2),
        end_date=now + timedelta(days=2, hours=2),
    )
    act_recent_done = Activity(
        org_id=org_rich.id,
        created_by=pres_u.id,
        title="Recent Workshop",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.COMPLETED,
        end_date=now - timedelta(days=5),
        updated_at=now - timedelta(days=5),
    )
    act_old_done = Activity(
        org_id=org_rich.id,
        created_by=pres_u.id,
        title="2025 Old Gala",
        type=ActivityType.GENERAL,
        status=ActivityStatus.COMPLETED,
        end_date=now - timedelta(days=90),
        updated_at=now - timedelta(days=90),
    )
    act_cancelled = Activity(
        org_id=org_rich.id,
        created_by=pres_u.id,
        title="Cancelled Trip",
        type=ActivityType.GENERAL,
        status=ActivityStatus.CANCELLED,
        end_date=now + timedelta(days=3),
    )
    for a in (act_live, act_recent_done, act_old_done, act_cancelled):
        db_session.add(a)
    await db_session.flush()

    g_org = await _seed_org_group(
        db_session, org_id=org_rich.id, creator_id=pres_u.id, name="Rich Club HQ"
    )
    g_live = await _seed_org_group(
        db_session, org_id=org_rich.id, creator_id=pres_u.id, name="AI Summit Chat", activity_id=act_live.id
    )
    g_recent = await _seed_org_group(
        db_session, org_id=org_rich.id, creator_id=pres_u.id, name="Recent WS Chat", activity_id=act_recent_done.id
    )
    g_old = await _seed_org_group(
        db_session, org_id=org_rich.id, creator_id=pres_u.id, name="Old Gala Chat", activity_id=act_old_done.id
    )
    g_cancel = await _seed_org_group(
        db_session, org_id=org_rich.id, creator_id=pres_u.id, name="Cancelled Chat", activity_id=act_cancelled.id
    )
    await db_session.commit()

    for g in (g_org, g_live, g_recent, g_old, g_cancel):
        fake_msg.seed_conversation(
            str(g.conversation_id),
            members=[{"kind": "human", "sub": pres_u.id, "role": "manager"}],
        )

    # 1. Inspect list_org_groups enrichment
    grp_tok = _mint_ai_jwt(ai_priv, scope="groups:manage_read")
    r_grps = await client.get(
        f"/ai-tools/v2/orgs/{org_rich.id}/groups",
        headers={"Authorization": f"Bearer {grp_tok}", "X-Campusly-Actor-Id": pres_u.id},
    )
    assert r_grps.status_code == 200, r_grps.text
    by_name = {g["name"]: g for g in r_grps.json()["groups"]}
    assert by_name["Rich Club HQ"]["group_kind"] == "org"
    assert by_name["Rich Club HQ"]["activity_title"] is None
    assert by_name["Rich Club HQ"]["is_recent_activity_group"] is False
    assert by_name["Rich Club HQ"]["created_at"] is not None

    assert by_name["AI Summit Chat"]["group_kind"] == "activity"
    assert by_name["AI Summit Chat"]["activity_title"] == "Live AI Summit"
    assert by_name["AI Summit Chat"]["is_recent_activity_group"] is True

    assert by_name["Recent WS Chat"]["group_kind"] == "activity"
    assert by_name["Recent WS Chat"]["is_recent_activity_group"] is True

    assert by_name["Old Gala Chat"]["group_kind"] == "activity"
    assert by_name["Old Gala Chat"]["is_recent_activity_group"] is False

    assert by_name["Cancelled Chat"]["group_kind"] == "activity"
    assert by_name["Cancelled Chat"]["is_recent_activity_group"] is False

    # 2. First-group follow-up fix on org with ZERO existing groups!
    s_start = (now + timedelta(days=3)).replace(microsecond=0)
    s_end = s_start + timedelta(hours=2)
    dm_cid = str(uuid.uuid4())
    first_action = {
        "type": "create_activity_bundle",
        "title": "Kickoff Mixer",
        "activity_type": "GENERAL",
        "create_group": True,
        "sessions": [
            {
                "session_date": s_start.date().isoformat(),
                "start_time": s_start.isoformat(),
                "end_time": s_end.isoformat(),
                "location": "Student Union",
            }
        ],
    }

    # With AI_SCHEDULER_SLICE1_ENABLED=False: emits Notify chip (despite 0 prior groups!), NO reminder chip
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", False)
    pid1 = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid1,
        owner_user_id=pres_u.id,
        conversation_id=dm_cid,
        org_id=org_fresh.id,
        revision=1,
        actions=[first_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_first = await client.post(
        f"/api/messaging/assistant/proposals/{pid1}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={"revision": 1, "decision": "approve", "variant": "publish"},
    )
    assert r_first.status_code == 200, r_first.text
    f_res = r_first.json()["execution_result"]
    assert f_res["group_conversation_id"] is not None
    assert f_res["follow_up_suggestions"] == ["Notify org groups about Kickoff Mixer"]

    # With AI_SCHEDULER_SLICE1_ENABLED=True: emits BOTH Notify chip AND V3-S1 reminder chip
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)
    pid2 = str(uuid.uuid4())
    second_action = {**first_action, "title": "Second Mixer"}
    fake_ai.seed_proposal(
        proposal_id=pid2,
        owner_user_id=pres_u.id,
        conversation_id=dm_cid,
        org_id=org_fresh.id,
        revision=1,
        actions=[second_action],
        allowed_variants=["publish", "draft"],
        preferred_variant="publish",
    )
    r_second = await client.post(
        f"/api/messaging/assistant/proposals/{pid2}/decisions",
        headers=_user_headers(pres_u, pres_s),
        json={"revision": 1, "decision": "approve", "variant": "publish"},
    )
    assert r_second.status_code == 200, r_second.text
    s_res = r_second.json()["execution_result"]
    assert "Notify org groups about Second Mixer" in s_res["follow_up_suggestions"]
    assert "Schedule a 24h reminder for Second Mixer" in s_res["follow_up_suggestions"]
