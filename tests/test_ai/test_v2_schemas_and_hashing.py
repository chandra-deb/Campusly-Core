"""Deterministic unit tests for V2 schemas (`extra='forbid'`), hashing, tokens, and `AIEngineClient` V2."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import ValidationError as PydanticValidationError
import pytest

from app.ai.client import AIEngineClient, AIEngineConflictError, AIEngineUnavailableError
from app.ai.tokens import (
    CoreToAITokenMinter,
    format_personal_agent_sub,
    parse_personal_agent_sub,
)
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    SessionStatus,
)
from app.schemas.ai_tools_v2 import (
    ActivityUpdateRequest,
    PersonalDmRequest,
    ProposalDecisionRequest,
    QuestionnaireQuestion,
    ValidateProposalInput,
    build_receipt_idempotency_key,
    compute_activity_version,
    compute_proposal_content_hash,
    validate_questionnaire_schema,
)
from tests.test_ai.test_v2_personal_assistant_and_concurrency import V2FakeAIEngine


def test_personal_agent_sub_helpers():
    assert format_personal_agent_sub("u-pres-1") == "pa-u-pres-1"
    assert parse_personal_agent_sub("pa-u-pres-1") == "u-pres-1"
    assert parse_personal_agent_sub("org-12-assistant") is None
    assert parse_personal_agent_sub("pa-") is None
    assert parse_personal_agent_sub("pa-bad space") is None
    with pytest.raises(ValueError):
        format_personal_agent_sub("")
    with pytest.raises(ValueError):
        format_personal_agent_sub("bad/slash")


def test_canonical_content_hash_and_idempotency_key():
    pid = uuid.uuid4()
    actions = [
        {
            "type": "create_activity_bundle",
            "title": "Python Workshop",
            "activity_type": "WORKSHOP",
            "sessions": [],
        }
    ]
    h_pub_1 = compute_proposal_content_hash(
        proposal_id=pid, revision=2, org_id=12, variant="publish", actions=actions
    )
    h_pub_2 = compute_proposal_content_hash(
        proposal_id=str(pid), revision=2, org_id=12, variant="publish", actions=actions
    )
    h_draft = compute_proposal_content_hash(
        proposal_id=pid, revision=2, org_id=12, variant="draft", actions=actions
    )
    h_rev3 = compute_proposal_content_hash(
        proposal_id=pid, revision=3, org_id=12, variant="publish", actions=actions
    )
    assert len(h_pub_1) == 64
    assert h_pub_1 == h_pub_2
    assert h_pub_1 != h_draft  # variant MUST be cryptographically bound!
    assert h_pub_1 != h_rev3

    assert build_receipt_idempotency_key(proposal_id=pid, revision=2, variant="publish") == f"{pid}:2:publish"
    assert build_receipt_idempotency_key(proposal_id=pid, revision=2, variant=None) == f"{pid}:2:cancel"


def test_compute_activity_version_sensitivity():
    now = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)
    act = SimpleNamespace(
        id=101,
        org_id=12,
        status=ActivityStatus.DRAFT,
        updated_at=now,
        title="Workshop",
        description="Desc",
        category="Tech",
        type=ActivityType.WORKSHOP,
        entry_mode=ActivityEntryMode.REGISTERED,
        registration_mode="INDIVIDUAL",
        max_participants=50,
        has_waitlist=False,
        waitlist_max=None,
        registration_open=None,
        registration_close=None,
        start_date=None,
        end_date=None,
        priority_departments=[],
        priority_academic_levels=[],
        required_platform_for_competition=None,
        requires_approval=False,
        questionnaire_schema={},
        reviewer_emails=[],
    )
    sess = SimpleNamespace(
        id=1,
        session_number=1,
        session_date=date(2026, 12, 26),
        start_time=now + timedelta(days=3),
        end_time=now + timedelta(days=3, hours=2),
        location="B201",
        status=SessionStatus.SCHEDULED,
    )
    v1 = compute_activity_version(act, [sess])
    v2 = compute_activity_version(act, [sess])
    assert v1.startswith("act-") and len(v1) == 20
    assert v1 == v2

    act.title = "Workshop Renamed"
    assert compute_activity_version(act, [sess]) != v1

    act.title = "Workshop"
    sess.location = "B202"
    assert compute_activity_version(act, [sess]) != v1


def test_questionnaire_and_action_schemas_strict_extra_forbid():
    # Empty normalization
    assert validate_questionnaire_schema({}) == {}
    assert validate_questionnaire_schema({"questions": []}) == {}

    # Valid multi-type questionnaire
    valid = validate_questionnaire_schema(
        {
            "questions": [
                {"id": "q1", "type": "text", "label": "Why?", "required": True, "max_length": 200},
                {
                    "id": "q2",
                    "type": "single_choice",
                    "label": "Track",
                    "options": ["Web", "AI"],
                },
                {"id": "q3", "type": "number", "label": "GPA", "min": 0, "max": 4},
                {"id": "q4", "type": "boolean", "label": "Have laptop?"},
                {"id": "q5", "type": "url", "label": "GitHub"},
            ]
        }
    )
    assert len(valid["questions"]) == 5

    # Rejects unexpected top-level keys, duplicate IDs, options on text, <2 options on choice
    with pytest.raises(ValueError):
        validate_questionnaire_schema({"questions": [], "extra": 1})
    with pytest.raises(ValueError):
        validate_questionnaire_schema(
            {
                "questions": [
                    {"id": "q1", "type": "text", "label": "A"},
                    {"id": "q1", "type": "text", "label": "B"},
                ]
            }
        )
    with pytest.raises(PydanticValidationError):
        QuestionnaireQuestion.model_validate(
            {"id": "q1", "type": "text", "label": "Bad", "options": ["A", "B"]}
        )
    with pytest.raises(PydanticValidationError):
        QuestionnaireQuestion.model_validate(
            {"id": "q1", "type": "single_choice", "label": "Bad", "options": ["OnlyOne"]}
        )
    with pytest.raises(PydanticValidationError):
        QuestionnaireQuestion.model_validate(
            {"id": "q1", "type": "number", "label": "Bad NaN", "min": float("nan")}
        )
    with pytest.raises(PydanticValidationError):
        QuestionnaireQuestion.model_validate(
            {"id": "q1", "type": "number", "label": "Bad Inf", "max": float("inf")}
        )
    with pytest.raises(PydanticValidationError):
        QuestionnaireQuestion.model_validate(
            {"id": "q1", "type": "number", "label": "Bad Bool", "min": True}
        )
    with pytest.raises(ValueError):
        compute_proposal_content_hash(
            proposal_id=uuid.uuid4(),
            revision=1,
            org_id=1,
            variant="execute",
            actions=[{"type": "x", "val": float("nan")}],
        )

    # ProposalDecisionRequest strict rules
    assert ProposalDecisionRequest(revision=1, decision="approve", variant="publish").variant == "publish"
    assert ProposalDecisionRequest(revision=1, decision="cancel").variant is None
    with pytest.raises(PydanticValidationError):
        ProposalDecisionRequest(revision=1, decision="approve")
    with pytest.raises(PydanticValidationError):
        ProposalDecisionRequest(revision=1, decision="cancel", variant="draft")
    with pytest.raises(PydanticValidationError):
        ProposalDecisionRequest.model_validate({"revision": 1, "decision": "cancel", "extra": True})

    # PersonalDmRequest forbids extra fields
    PersonalDmRequest.model_validate({})
    with pytest.raises(PydanticValidationError):
        PersonalDmRequest.model_validate({"unexpected": 1})

    # ActivityUpdateRequest rejects empty, naive datetimes, and extra/team fields
    with pytest.raises(PydanticValidationError):
        ActivityUpdateRequest.model_validate({})
    with pytest.raises(PydanticValidationError):
        ActivityUpdateRequest.model_validate({"title": "Valid", "team_size_min": 2})
    with pytest.raises(PydanticValidationError):
        ActivityUpdateRequest.model_validate({"registration_close": "2026-12-26T12:00:00"})

    # create_activity_bundle MUST be sole action in ValidateProposalInput
    with pytest.raises(PydanticValidationError):
        ValidateProposalInput.model_validate(
            {
                "org_id": 1,
                "actions": [
                    {
                        "type": "create_activity_bundle",
                        "title": "Solo Only",
                        "activity_type": "WORKSHOP",
                    },
                    {
                        "type": "activate_attendance_window",
                        "activity_id": 1,
                        "window_id": 1,
                    },
                ],
            }
        )

    # Duplicate student_ids rejected
    with pytest.raises(PydanticValidationError):
        ValidateProposalInput.model_validate(
            {
                "org_id": 1,
                "actions": [
                    {
                        "type": "assign_session_volunteers",
                        "activity_id": 1,
                        "session_id": 1,
                        "student_ids": [5, 5],
                    }
                ],
            }
        )


async def test_ai_engine_client_v2_methods_wire_contract():
    core_priv = Ed25519PrivateKey.generate()
    fake_ai = V2FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-v2-unit",
        issuer="campusly-core",
    )
    minter = CoreToAITokenMinter(
        private_key=core_priv,
        kid="core-v2-unit",
        issuer="campusly-core",
        ttl_seconds=120,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle)) as http_client:
        client = AIEngineClient(
            base_url="http://ai.test",
            minter=minter,
            http_client=http_client,
        )

        cid = str(uuid.uuid4())
        await client.register_personal_dm(
            user_id="u-pres-1",
            conversation_id=cid,
            agent_sub="pa-u-pres-1",
            agent_joined_seq=0,
            actor_id="u-pres-1",
        )
        # Idempotent replay succeeds
        await client.register_personal_dm(
            user_id="u-pres-1",
            conversation_id=cid,
            agent_sub="pa-u-pres-1",
            agent_joined_seq=0,
            actor_id="u-pres-1",
        )
        # Conflicting conversation_id raises AIEngineConflictError
        with pytest.raises(AIEngineConflictError):
            await client.register_personal_dm(
                user_id="u-pres-1",
                conversation_id=str(uuid.uuid4()),
                agent_sub="pa-u-pres-1",
                actor_id="u-pres-1",
            )

        pid = str(uuid.uuid4())
        fake_ai.seed_proposal(
            proposal_id=pid,
            owner_user_id="u-pres-1",
            conversation_id=cid,
            org_id=12,
            revision=1,
            allowed_variants=["publish", "draft"],
            actions=[
                {
                    "type": "create_activity_bundle",
                    "title": "Wire Test",
                    "activity_type": "WORKSHOP",
                    "sessions": [],
                }
            ],
        )

        # GET proposal works for owner, 404 for foreign actor
        r_own = await client.get_proposal(proposal_id=pid, actor_id="u-pres-1")
        assert r_own.status_code == 200
        r_other = await client.get_proposal(proposal_id=pid, actor_id="u-other")
        assert r_other.status_code == 404

        # begin-decision + finalize-decision wire flow
        r_begin = await client.begin_proposal_decision(
            proposal_id=pid,
            actor_id="u-pres-1",
            revision=1,
            decision="approve",
            variant="draft",
        )
        assert r_begin.status_code == 200
        bdata = json.loads(r_begin.body)
        assert bdata["status"] == "executing"

        r_fin = await client.finalize_proposal_decision(
            proposal_id=pid,
            actor_id="u-pres-1",
            payload={
                "revision": 1,
                "decision": "approve",
                "variant": "draft",
                "receipt_id": str(uuid.uuid4()),
                "content_hash": bdata["content_hash"],
                "execution_status": "succeeded",
                "execution_result": {
                    "summary": "Saved draft",
                    "activity_id": 99,
                    "activity_status": "DRAFT",
                    "created_session_ids": [],
                    "created_window_ids": [],
                    "assigned_volunteer_student_ids": [],
                    "group_conversation_id": None,
                },
                "error": None,
                "revert_to_pending": False,
            },
        )
        assert r_fin.status_code == 200
        assert json.loads(r_fin.body)["status"] == "executed"

        # 503 on finalize maps to AIEngineUnavailableError
        fake_ai.fail_finalize_status = 503
        with pytest.raises(AIEngineUnavailableError):
            await client.finalize_proposal_decision(
                proposal_id=pid,
                actor_id="u-pres-1",
                payload={"revision": 1},
            )


async def test_ai_tools_v2_fail_closed_and_no_store_when_disabled(monkeypatch):
    """Verify `/ai-tools/v2/*` fails closed with 503 + Cache-Control: no-store when AI_ENGINE_ENABLED=False."""
    from app.ai.runtime import reset_ai_runtime
    from app.core.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", False)
    reset_ai_runtime()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as ac:
        for method, path in (
            ("GET", "/ai-tools/v2/users/u-1/context"),
            ("GET", "/ai-tools/v2/orgs/1/activities"),
            ("GET", "/ai-tools/v2/activities/1"),
            ("GET", "/ai-tools/v2/activities/1/attendance-report"),
            ("GET", "/ai-tools/v2/orgs/1/attendance-report?session_date=2026-12-23"),
            ("GET", "/ai-tools/v2/students/search?q=Rahim"),
            ("POST", "/ai-tools/v2/proposals/validate"),
        ):
            r = await ac.request(method, path)
            assert r.status_code == 503, f"Expected 503 on {method} {path}, got {r.status_code}"
            assert r.headers.get("cache-control") == "no-store"

