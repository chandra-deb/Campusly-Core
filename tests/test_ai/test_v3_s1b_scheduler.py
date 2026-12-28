"""Real-PostgreSQL tests for V3-S1b Composable Scheduled Actions (all 7 conformance suites)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Optional
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx
from pydantic import SecretStr
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient
from app.ai.keyring import serialize_public_key_spki_pem
from app.ai.runtime import get_optional_ai_client, init_ai_runtime, reset_ai_runtime
from app.core import database as core_database
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.keyring import serialize_private_key_pkcs8_pem
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    reset_messaging_runtime,
)
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.activity_registration import ActivityRegistration
from app.models.attendance_window import AttendanceWindow
from app.models.session_volunteer import SessionVolunteer
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
)
from app.models.messaging import (
    AIApprovalReceipt,
    AIPersonalDm,
    MessagingGroup,
    MessagingGroupActivity,
)
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.scheduled_action import ScheduledAction, ScheduledActionEvent
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import (
    ScheduleActionAction,
    compute_activity_facts_version,
    compute_activity_version,
    compute_proposal_content_hash,
    compute_scheduled_payload_hash,
    serialize_v2_action,
)
from app.services.activity_service import ActivityService
from app.services.permission_service import (
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_GROUP_NOTICE_SEND,
)
from app.services.personal_assistant_executor import (
    ProposalExecutionError,
    execute_approved_proposal,
)
import app.services.scheduled_action_service as sched_svc_mod
from app.services.scheduled_action_service import (
    ScheduledActionService,
    reconcile_scheduled_actions_for_activity_tx,
    sweep_due_scheduled_actions,
    sweep_terminal_scheduled_actions,
    sweep_unsynced_scheduled_action_notifications,
)
from tests.migrations import downgrade, migrate
from tests.test_ai.test_ai_tools_api import _mint_ai_jwt
from tests.test_ai.test_v3_m2_command_center import (
    V3M2FakeAIEngine,
    V3M2FakeMessagingEngine,
    _seed_org_group,
    _seed_user_student,
    _user_headers,
)

WAIT_TIMEOUT = 15.0


class V3S1FakeAIEngine(V3M2FakeAIEngine):
    """Extends V3M2FakeAIEngine with V3-S1a `POST /v1/personal-dms/{user_id}/notifications`."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.notifications_received: list[dict[str, Any]] = []
        self._notif_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail_notify_for_user: dict[str, list[tuple[int, str]]] = {}
        self.personal_dm_put_count: dict[str, int] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        parts = [p for p in path.split("/") if p]

        # Track PUT /v1/personal-dms/{user_id} calls (for 404 force_resync assertion)
        if (
            method == "PUT"
            and len(parts) == 3
            and parts[0] == "v1"
            and parts[1] == "personal-dms"
        ):
            uid = parts[2]
            self.personal_dm_put_count[uid] = self.personal_dm_put_count.get(uid, 0) + 1
            return super().handle(request)

        # POST /v1/personal-dms/{user_id}/notifications
        if (
            method == "POST"
            and len(parts) == 4
            and parts[0] == "v1"
            and parts[1] == "personal-dms"
            and parts[3] == "notifications"
        ):
            self._verify(request, "personal_dms:notify")
            uid = parts[2]
            faults = self.fail_notify_for_user.get(uid)
            if faults:
                sc, err_code = faults.pop(0)
                return httpx.Response(sc, json={"error": err_code, "message": err_code})
            body = json.loads(request.content.decode("utf-8"))
            # Mirror strict V3-S1a validation (no bool activity_id)
            if isinstance(body.get("activity_id"), bool):
                return httpx.Response(422, json={"error": "validation_error"})
            ikey = str(body["idempotency_key"])
            if (uid, ikey) in self._notif_by_key:
                return httpx.Response(200, json=self._notif_by_key[(uid, ikey)])
            rec = {"user_id": uid, **body}
            resp_body = {
                "notification_id": str(uuid.uuid4()),
                "run_id": str(uuid.uuid4()),
                "idempotency_key": ikey,
                "status": "queued",
            }
            self._notif_by_key[(uid, ikey)] = resp_body
            self.notifications_received.append(rec)
            return httpx.Response(202, json=resp_body)

        return super().handle(request)


@pytest_asyncio.fixture
async def v3s1_env(monkeypatch):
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
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KID", "msg-v3s1-k1")
    monkeypatch.setattr(settings, "MESSAGING_SIGNING_KEY_FILE", None)
    monkeypatch.setattr(
        settings,
        "MESSAGING_SIGNING_KEY_PEM",
        SecretStr(serialize_private_key_pkcs8_pem(msg_priv).decode("utf-8")),
    )
    monkeypatch.setattr(settings, "AI_ENGINE_ENABLED", True)
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENGINE_HTTP_URL", "http://ai-engine.test")
    monkeypatch.setattr(settings, "AI_CORE_JWT_ISSUER", "campusly-core")
    monkeypatch.setattr(settings, "AI_CORE_SIGNING_KID", "core-v3s1-k1")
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
        json.dumps({"ai-test-k1": serialize_public_key_spki_pem(ai_priv).decode("utf-8")}),
    )
    reset_messaging_runtime()
    reset_ai_runtime()

    fake_msg = V3M2FakeMessagingEngine(
        public_key=msg_priv.public_key(),
        kid="msg-v3s1-k1",
        app_id="campusly",
        issuer="campusly-core-test",
    )
    fake_ai = V3S1FakeAIEngine(
        public_key=core_priv.public_key(),
        kid="core-v3s1-k1",
        issuer="campusly-core",
    )
    msg_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_msg.handle))
    ai_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_ai.handle))
    msg_client = MessagingEngineClient(
        base_url="http://engine.test",
        minter=get_messaging_minter(),
        http_client=msg_http,
    )
    ai_minter, _, _ = init_ai_runtime(settings)
    ai_client = AIEngineClient(
        base_url="http://ai-engine.test",
        minter=ai_minter,
        http_client=ai_http,
    )
    app.dependency_overrides[get_engine_client] = lambda: msg_client
    app.dependency_overrides[get_optional_ai_client] = lambda: ai_client

    try:
        yield {
            "fake_msg": fake_msg,
            "fake_ai": fake_ai,
            "msg_client": msg_client,
            "ai_client": ai_client,
            "ai_priv": ai_priv,
        }
    finally:
        app.dependency_overrides.pop(get_engine_client, None)
        app.dependency_overrides.pop(get_optional_ai_client, None)
        await msg_http.aclose()
        await ai_http.aclose()
        reset_messaging_runtime()
        reset_ai_runtime()


async def _seed_org_and_president(
    session: AsyncSession,
    *,
    org_name: str = "CESS",
) -> tuple[Organization, User, Student]:
    org = Organization(name=org_name, is_active=True)
    session.add(org)
    await session.flush()
    assert org.id is not None

    pres, pres_stu = await _seed_user_student(session, prefix="pres", name="President Ali")
    assert pres_stu is not None and pres_stu.id is not None
    session.add(
        OrganizationRole(
            student_id=pres_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await session.flush()
    return org, pres, pres_stu


async def _seed_activity_with_session(
    session: AsyncSession,
    *,
    org_id: int,
    creator_id: str,
    title: str = "AI Workshop",
    status: ActivityStatus = ActivityStatus.DRAFT,
    days_ahead: int = 10,
    location: str = "Hall B201",
) -> tuple[Activity, ActivitySession]:
    now = datetime.now(timezone.utc)
    s_start = (now + timedelta(days=days_ahead)).replace(minute=0, second=0, microsecond=0)
    s_end = s_start + timedelta(hours=2)
    act = Activity(
        title=title,
        description="Campus workshop",
        type=ActivityType.WORKSHOP,
        status=status,
        org_id=org_id,
        created_by=creator_id,
        start_date=s_start,
        end_date=s_end,
        registration_open=now - timedelta(days=1),
        registration_close=s_start - timedelta(hours=2),
        max_participants=80,
    )
    session.add(act)
    await session.flush()
    assert act.id is not None
    sess = ActivitySession(
        activity_id=act.id,
        session_number=1,
        session_date=s_start.date(),
        start_time=s_start,
        end_time=s_end,
        location=location,
        status=SessionStatus.SCHEDULED,
    )
    session.add(sess)
    await session.flush()
    assert sess.id is not None
    return act, sess


def _make_payload_hash_pair(action_dict: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return action_dict, compute_scheduled_payload_hash(action_dict)


# =============================================================================
# 1. Migration, DB CHECK Constraints & FK/Outbox-Safe Retention Sweep
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_migration_constraints_and_fk_outbox_safe_retention(postgres_url):
    """Category 1: incremental upgrade, downgrade guard, CHECK constraints & retention safety."""
    schema = f"v3s1_mig_{uuid.uuid4().hex}"
    sync_engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    try:
        with sync_engine.connect() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            conn.execute(text(f'SET search_path TO "{schema}"'))
            conn.commit()

            # Incremental upgrade from V2 head a9d4e7c2f510 -> b4c8e1f3a920
            migrate(conn, "a9d4e7c2f510")
            tables_before = set(inspect(conn).get_table_names(schema=schema))
            assert "scheduled_actions" not in tables_before
            assert "scheduled_action_events" not in tables_before

            migrate(conn, "b4c8e1f3a920")
            tables_after = set(inspect(conn).get_table_names(schema=schema))
            assert "scheduled_actions" in tables_after
            assert "scheduled_action_events" in tables_after

            # Seed base user & org
            uid = str(uuid.uuid4())
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, name, user_type, is_active, email_verified) "
                    "VALUES (:id, :email, 'x', 'Sched Owner', 'STUDENT', true, true)"
                ),
                {"id": uid, "email": f"{uid[:8]}@nuist.edu.cn"},
            )
            org_id = conn.execute(
                text("INSERT INTO organizations (name, is_active) VALUES ('Mig Org', true) RETURNING id")
            ).scalar_one()
            conn.commit()

            now_iso = datetime.now(timezone.utc).isoformat()
            future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            base_params = {
                "id": str(uuid.uuid4()),
                "org_id": org_id,
                "uid": uid,
                "sha": "a" * 64,
                "run_at": future_iso,
                "now": now_iso,
            }

            # Insert valid row -> downgrade guard MUST refuse
            conn.execute(
                text(
                    "INSERT INTO scheduled_actions "
                    "(id, org_id, owner_user_id, action_type, title, action_payload, payload_sha256, "
                    "trigger_type, run_at, status, chain_depth, edit_rev, attempts, max_attempts, "
                    "stale_policy, created_at, updated_at) "
                    "VALUES (:id, :org_id, :uid, 'publish_activity', 'Publish Event', '{}'::jsonb, :sha, "
                    "'at_time', :run_at, 'pending', 0, 1, 0, 4, 'pause_on_change', :now, :now)"
                ),
                base_params,
            )
            conn.commit()

            with pytest.raises(Exception, match="scheduled_actions"):
                downgrade(conn, "a9d4e7c2f510")
            conn.rollback()

            # DB CHECK constraint verifications
            # 1) ck_sa_lease_pair: lease_token without leased_until
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO scheduled_actions "
                        "(id, org_id, owner_user_id, action_type, title, action_payload, payload_sha256, "
                        "trigger_type, run_at, status, lease_token, chain_depth, edit_rev, attempts, max_attempts, "
                        "stale_policy, created_at, updated_at) "
                        "VALUES (:id, :org_id, :uid, 'publish_activity', 'Lease Test', '{}'::jsonb, :sha, "
                        "'at_time', :run_at, 'running', :tok, 0, 1, 1, 4, 'pause_on_change', :now, :now)"
                    ),
                    {**base_params, "id": str(uuid.uuid4()), "tok": str(uuid.uuid4())},
                )
            conn.rollback()

            # 2) ck_sa_pause_reason_pair: paused_stale without pause_reason
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO scheduled_actions "
                        "(id, org_id, owner_user_id, action_type, title, action_payload, payload_sha256, "
                        "trigger_type, run_at, status, chain_depth, edit_rev, attempts, max_attempts, "
                        "stale_policy, created_at, updated_at) "
                        "VALUES (:id, :org_id, :uid, 'publish_activity', 'Pause Test', '{}'::jsonb, :sha, "
                        "'at_time', :run_at, 'paused_stale', 0, 1, 0, 4, 'pause_on_change', :now, :now)"
                    ),
                    {**base_params, "id": str(uuid.uuid4())},
                )
            conn.rollback()

            # 3) ck_sa_non_waiting_run_at: pending with NULL run_at
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO scheduled_actions "
                        "(id, org_id, owner_user_id, action_type, title, action_payload, payload_sha256, "
                        "trigger_type, run_at, status, chain_depth, edit_rev, attempts, max_attempts, "
                        "stale_policy, created_at, updated_at) "
                        "VALUES (:id, :org_id, :uid, 'publish_activity', 'Null RunAt', '{}'::jsonb, :sha, "
                        "'at_time', NULL, 'pending', 0, 1, 0, 4, 'pause_on_change', :now, :now)"
                    ),
                    {**base_params, "id": str(uuid.uuid4())},
                )
            conn.rollback()

            # 4) ck_sa_source_revision_pair: source_proposal_id without source_revision
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO scheduled_actions "
                        "(id, org_id, owner_user_id, source_proposal_id, action_type, title, action_payload, payload_sha256, "
                        "trigger_type, run_at, status, chain_depth, edit_rev, attempts, max_attempts, "
                        "stale_policy, created_at, updated_at) "
                        "VALUES (:id, :org_id, :uid, :pid, 'publish_activity', 'Source Pair', '{}'::jsonb, :sha, "
                        "'at_time', :run_at, 'pending', 0, 1, 0, 4, 'pause_on_change', :now, :now)"
                    ),
                    {**base_params, "id": str(uuid.uuid4()), "pid": str(uuid.uuid4())},
                )
            conn.rollback()

            # 5) ck_sa_attempts_bounds: attempts > max_attempts
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO scheduled_actions "
                        "(id, org_id, owner_user_id, action_type, title, action_payload, payload_sha256, "
                        "trigger_type, run_at, status, chain_depth, edit_rev, attempts, max_attempts, "
                        "stale_policy, created_at, updated_at) "
                        "VALUES (:id, :org_id, :uid, 'publish_activity', 'Attempts Bounds', '{}'::jsonb, :sha, "
                        "'at_time', :run_at, 'pending', 0, 1, 5, 4, 'pause_on_change', :now, :now)"
                    ),
                    {**base_params, "id": str(uuid.uuid4())},
                )
            conn.rollback()

            # Empty table -> downgrade to a9d4e7c2f510 and re-upgrade to head succeed cleanly
            conn.execute(text("DELETE FROM scheduled_actions"))
            conn.commit()
            downgrade(conn, "a9d4e7c2f510")
            assert "scheduled_actions" not in set(inspect(conn).get_table_names(schema=schema))
            migrate(conn, "head")
            conn.commit()
            assert "scheduled_actions" in set(inspect(conn).get_table_names(schema=schema))

        # FK/outbox-safe retention sweep on isolated async NullPool engine
        async_engine = create_async_engine(
            postgres_url,
            poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema}},
        )
        maker = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
        try:
            old_ts = datetime.now(timezone.utc) - timedelta(days=120)
            async with maker() as s:
                # 1) Old succeeded parent with still-paused child -> MUST NOT be deleted
                p_keep = ScheduledAction(
                    org_id=org_id,
                    owner_user_id=uid,
                    action_type="publish_activity",
                    title="Keep Parent",
                    action_payload={"type": "publish_activity", "activity_id": 1},
                    payload_sha256="a" * 64,
                    trigger_type="at_time",
                    run_at=old_ts,
                    status="succeeded",
                    chain_depth=0,
                    executed_at=old_ts,
                    created_at=old_ts,
                    updated_at=old_ts,
                )
                s.add(p_keep)
                await s.flush()
                c_paused = ScheduledAction(
                    org_id=org_id,
                    owner_user_id=uid,
                    action_type="post_group_notice",
                    title="Paused Child",
                    action_payload={"type": "post_group_notice", "conversation_ids": [], "text": "Hi"},
                    payload_sha256="b" * 64,
                    trigger_type="after_schedule",
                    depends_on_schedule_id=p_keep.id,
                    delay_minutes=0,
                    run_at=old_ts,
                    status="paused_stale",
                    pause_reason="activity_facts_changed",
                    chain_depth=1,
                    created_at=old_ts,
                    updated_at=old_ts,
                )
                # 2) Old terminal row with unsent deliverable DM event (< 10 attempts) -> MUST NOT be deleted
                p_outbox = ScheduledAction(
                    org_id=org_id,
                    owner_user_id=uid,
                    action_type="publish_activity",
                    title="Outbox Protected",
                    action_payload={"type": "publish_activity", "activity_id": 2},
                    payload_sha256="c" * 64,
                    trigger_type="at_time",
                    run_at=old_ts,
                    status="failed",
                    executed_at=old_ts,
                    created_at=old_ts,
                    updated_at=old_ts,
                )
                s.add_all([c_paused, p_outbox])
                await s.flush()
                s.add(
                    ScheduledActionEvent(
                        scheduled_action_id=p_outbox.id,
                        recipient_user_id=uid,
                        event_type="failed",
                        edit_rev=1,
                        to_status="failed",
                        detail={"headline": "Failed", "body": "Err", "severity": "error"},
                        notify_dm=True,
                        dm_notified_at=None,
                        dm_notify_attempts=3,
                        created_at=old_ts,
                    )
                )
                # 3) Old terminal parent + old terminal child (events notified / dead-lettered) -> BOTH deleted!
                p_del = ScheduledAction(
                    org_id=org_id,
                    owner_user_id=uid,
                    action_type="publish_activity",
                    title="Delete Parent",
                    action_payload={"type": "publish_activity", "activity_id": 3},
                    payload_sha256="d" * 64,
                    trigger_type="at_time",
                    run_at=old_ts,
                    status="succeeded",
                    chain_depth=0,
                    executed_at=old_ts,
                    created_at=old_ts,
                    updated_at=old_ts,
                )
                s.add(p_del)
                await s.flush()
                c_del = ScheduledAction(
                    org_id=org_id,
                    owner_user_id=uid,
                    action_type="post_group_notice",
                    title="Delete Child",
                    action_payload={"type": "post_group_notice", "conversation_ids": [], "text": "Done"},
                    payload_sha256="e" * 64,
                    trigger_type="after_schedule",
                    depends_on_schedule_id=p_del.id,
                    delay_minutes=0,
                    run_at=old_ts,
                    status="succeeded",
                    chain_depth=1,
                    executed_at=old_ts,
                    created_at=old_ts,
                    updated_at=old_ts,
                )
                s.add(c_del)
                await s.flush()
                s.add(
                    ScheduledActionEvent(
                        scheduled_action_id=p_del.id,
                        recipient_user_id=uid,
                        event_type="succeeded",
                        edit_rev=1,
                        to_status="succeeded",
                        detail={"headline": "Done", "body": "Ok", "severity": "success"},
                        notify_dm=True,
                        dm_notified_at=None,
                        dm_notify_attempts=10,  # dead-lettered -> safe to drop
                        created_at=old_ts,
                    )
                )
                await s.commit()

            ret = await sweep_terminal_scheduled_actions(
                session_maker=maker, retention_days=90
            )
            assert ret["deleted"] == 2

            async with maker() as s:
                remaining_ids = {r.id for r in (await s.exec(select(ScheduledAction))).all()}
                assert p_keep.id in remaining_ids
                assert c_paused.id in remaining_ids
                assert p_outbox.id in remaining_ids
                assert p_del.id not in remaining_ids
                assert c_del.id not in remaining_ids
        finally:
            await async_engine.dispose()
    finally:
        with sync_engine.connect() as cleanup:
            cleanup.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            cleanup.commit()
        sync_engine.dispose()


# =============================================================================
# 2. Chaining (`depends_on_ref` + `include_parent_created_group`), `create_group`
#    Retry With Single Push, Permanent `create_group` Failure & Cascade Cancel
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_chained_publish_and_notice_with_group_create_retry_and_cascade(
    client, db_session: AsyncSession, v3s1_env, monkeypatch
):
    """Category 2: atomic 2-step chain, transient/permanent create_group, single push & cascade."""
    fake_msg: V3M2FakeMessagingEngine = v3s1_env["fake_msg"]
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]
    msg_client: MessagingEngineClient = v3s1_env["msg_client"]
    ai_client: AIEngineClient = v3s1_env["ai_client"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="CESS")
    act, sess = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Robotics Launch"
    )
    cess_grp = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres.id, name="CESS Main", assistant_enabled=True
    )
    fake_msg.seed_conversation(
        str(cess_grp.conversation_id),
        members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
    )

    headers = _user_headers(pres)
    dm_resp = await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    assert dm_resp.status_code == 200
    dm_id = dm_resp.json()["conversation_id"]

    # Track student push calls to prove single delivery across create_group retries!
    push_calls: list[int] = []

    def _fake_push(activity_id: int, _title: str) -> None:
        push_calls.append(activity_id)

    monkeypatch.setattr(sched_svc_mod, "notify_activity_published_background", _fake_push)

    act_ver = compute_activity_version(act, [sess])
    facts_ver = compute_activity_facts_version(act, [sess])
    run_at = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)

    actions = [
        {
            "type": "schedule_action",
            "title": "Publish Robotics Launch",
            "step_ref": "pub1",
            "trigger": {"type": "at_time", "run_at": run_at.isoformat()},
            "action": {
                "type": "publish_activity",
                "activity_id": act.id,
                "expected_version": act_ver,
                "create_group": True,
            },
        },
        {
            "type": "schedule_action",
            "title": "Announce Robotics Launch",
            "trigger": {
                "type": "after_schedule",
                "depends_on_ref": "pub1",
                "delay_minutes": 0,
            },
            "action": {
                "type": "post_group_notice",
                "conversation_ids": [str(cess_grp.conversation_id)],
                "include_parent_created_group": True,
                "title": "Robotics Launch Open!",
                "text": "Registration is now live in Hall B201.",
                "save_as_knowledge": True,
                "linked_activity_id": act.id,
                "expected_facts_version": facts_ver,
            },
        },
    ]
    pid = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): act_ver},
        actions=actions,
    )

    r_dec = await client.post(
        f"/api/messaging/assistant/proposals/{pid}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec.status_code == 200, r_dec.text
    exec_res = r_dec.json()["execution_result"]
    assert len(exec_res["scheduled_action_ids"]) == 2
    step1_id = uuid.UUID(exec_res["scheduled_action_ids"][0])
    step2_id = uuid.UUID(exec_res["scheduled_action_ids"][1])

    row1 = await db_session.get(ScheduledAction, step1_id)
    row2 = await db_session.get(ScheduledAction, step2_id)
    assert row1 is not None and row2 is not None
    assert row1.status == "pending" and row1.chain_depth == 0
    assert row2.status == "waiting_parent" and row2.chain_depth == 1
    assert row2.depends_on_schedule_id == row1.id and row2.run_at is None

    # Make Step 1 due and inject transient 503 on Messaging POST /v1/conversations
    row1.run_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.add(row1)
    await db_session.flush()

    def _fail_create_503(method: str, path: str, _req: httpx.Request) -> Optional[httpx.Response]:
        if method == "POST" and path == "/v1/conversations":
            return httpx.Response(503, json={"error": "engine_down"})
        return None

    fake_msg.fault_hook = _fail_create_503
    try:
        sw1 = await sweep_due_scheduled_actions(
            session_maker=core_database.async_session_maker,
            engine_client=msg_client,
            ai_client=ai_client,
        )
        assert sw1["claimed"] == 1
        assert sw1["retried"] == 1
    finally:
        fake_msg.fault_hook = None

    await db_session.refresh(act)
    await db_session.refresh(row1)
    await db_session.refresh(row2)
    assert act.status == ActivityStatus.PUBLISHED
    assert row1.status == "pending"
    assert row1.attempts == 1
    assert (row1.delivery_progress or {}).get("db_committed") is True
    assert row1.next_attempt_at is not None
    assert push_calls == []  # Push NOT sent yet while create_group is retrying!
    assert row2.status == "waiting_parent"

    # Retry succeeds -> creates group, fires push ONCE, arms Step 2, then Step 2 delivers to BOTH groups!
    row1.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.add(row1)
    await db_session.flush()

    sw2 = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw2["succeeded"] >= 2

    await db_session.refresh(row1)
    await db_session.refresh(row2)
    assert row1.status == "succeeded"
    assert row1.executed_at is not None
    new_group_cid = (row1.execution_result or {}).get("group_conversation_id")
    assert new_group_cid is not None
    assert push_calls == [act.id]  # Strictly ONCE!

    assert row2.status == "succeeded"
    assert row2.executed_at is not None
    sent_cids = {m["conversation_id"] for m in fake_msg.sent_messages}
    assert str(cess_grp.conversation_id) in sent_cids
    assert str(new_group_cid) in sent_cids
    for msg in fake_msg.sent_messages:
        meta = msg["metadata"]
        assert meta["v"] == 1
        assert meta["kind"] == "org_notice"
        assert meta["orgId"] == org.id
        assert meta["orgName"] == "CESS"
        assert meta["skipKnowledgeExtraction"] is True
        assert meta["scheduledActionId"] == str(row2.id)
        assert meta["proposalId"] == pid

    # --- Sub-case 2b: Cascade cancel on parent cancel (zero sends) ---
    act2, sess2 = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Cascade Event"
    )
    act2_ver = compute_activity_version(act2, [sess2])
    facts2_ver = compute_activity_facts_version(act2, [sess2])
    pid2 = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid2,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act2.id): act2_ver},
        actions=[
            {
                "type": "schedule_action",
                "title": "Publish Cascade Event",
                "step_ref": "p2",
                "trigger": {"type": "at_time", "run_at": run_at.isoformat()},
                "action": {
                    "type": "publish_activity",
                    "activity_id": act2.id,
                    "expected_version": act2_ver,
                    "create_group": False,
                },
            },
            {
                "type": "schedule_action",
                "title": "Cascade Notice",
                "trigger": {"type": "after_schedule", "depends_on_ref": "p2", "delay_minutes": 5},
                "action": {
                    "type": "post_group_notice",
                    "conversation_ids": [str(cess_grp.conversation_id)],
                    "text": "Should never send",
                    "linked_activity_id": act2.id,
                    "expected_facts_version": facts2_ver,
                },
            },
        ],
    )
    r_dec2 = await client.post(
        f"/api/messaging/assistant/proposals/{pid2}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec2.status_code == 200, r_dec2.text
    c_p1, c_p2 = r_dec2.json()["execution_result"]["scheduled_action_ids"]

    r_can = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{c_p1}/cancel",
        json={"expected_edit_rev": 1},
        headers=headers,
    )
    assert r_can.status_code == 200, r_can.text
    assert r_can.json()["status"] == "cancelled"
    child_after = await db_session.get(ScheduledAction, uuid.UUID(c_p2))
    assert child_after is not None
    assert child_after.status == "cancelled"
    assert child_after.error_code == "parent_cancelled"

    # --- Sub-case 2c: Permanent create_group 400 -> Step 1 succeeded(group_create_failed), push once ---
    act3, sess3 = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Perm Group Fail Event"
    )
    act3_ver = compute_activity_version(act3, [sess3])
    pid3 = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid3,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act3.id): act3_ver},
        actions=[
            {
                "type": "schedule_action",
                "title": "Publish Perm Group Fail",
                "trigger": {"type": "at_time", "run_at": run_at.isoformat()},
                "action": {
                    "type": "publish_activity",
                    "activity_id": act3.id,
                    "expected_version": act3_ver,
                    "create_group": True,
                },
            }
        ],
    )
    r_dec3 = await client.post(
        f"/api/messaging/assistant/proposals/{pid3}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec3.status_code == 200
    s3_id = uuid.UUID(r_dec3.json()["execution_result"]["scheduled_action_ids"][0])
    s3_row = await db_session.get(ScheduledAction, s3_id)
    assert s3_row is not None
    s3_row.run_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.add(s3_row)
    await db_session.flush()

    def _fail_create_400(method: str, path: str, _req: httpx.Request) -> Optional[httpx.Response]:
        if method == "POST" and path == "/v1/conversations":
            return httpx.Response(400, json={"error": "bad_request"})
        return None

    fake_msg.fault_hook = _fail_create_400
    try:
        sw3 = await sweep_due_scheduled_actions(
            session_maker=core_database.async_session_maker,
            engine_client=msg_client,
            ai_client=ai_client,
        )
        assert sw3["succeeded_warning"] == 1
    finally:
        fake_msg.fault_hook = None

    await db_session.refresh(act3)
    await db_session.refresh(s3_row)
    assert act3.status == ActivityStatus.PUBLISHED
    assert s3_row.status == "succeeded"
    assert s3_row.error_code == "group_create_failed"
    assert (s3_row.execution_result or {}).get("group_conversation_id") is None
    assert push_calls == [act.id, act3.id]


# =============================================================================
# 3. NullPool Concurrency: Lock-Order Deadlock Freedom, SKIP LOCKED, Lease
#    Fencing & Inclusive 25-Active-Schedule Cap
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_nullpool_concurrency_deadlocks_skip_locked_lease_fencing_and_cap(
    postgres_url, monkeypatch
):
    """Category 3: real PostgreSQL NullPool concurrency barriers with zero deadlocks."""
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", False)
    monkeypatch.setattr(
        sched_svc_mod, "notify_activity_published_background", lambda *_a, **_kw: None
    )

    schema = f"v3s1_conc_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(
        postgres_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with engine.connect() as conn:
            await conn.run_sync(migrate)

        # Seed org, president, activity with 2 sessions
        async with maker() as s:
            org, pres, _ = await _seed_org_and_president(s, org_name="Conc Org")
            act, sess1 = await _seed_activity_with_session(
                s, org_id=org.id, creator_id=pres.id, title="Race Event", status=ActivityStatus.PUBLISHED
            )
            s2_start = sess1.start_time + timedelta(days=1)
            sess2 = ActivitySession(
                activity_id=act.id,
                session_number=2,
                session_date=s2_start.date(),
                start_time=s2_start,
                end_time=s2_start + timedelta(hours=2),
                location="Hall C301",
                status=SessionStatus.SCHEDULED,
            )
            s.add(sess2)
            await s.flush()
            assert sess2.id is not None

            # Seed 2 due schedules (1 anchored to sess2, 1 parent-child chain to cancel)
            now = datetime.now(timezone.utc)
            ver_now = compute_activity_version(act, [sess1, sess2])
            p_upd, h_upd = _make_payload_hash_pair(
                {
                    "type": "update_activity",
                    "activity_id": act.id,
                    "expected_version": ver_now,
                    "patch": {"description": "Race updated desc"},
                }
            )
            sa_due = ScheduledAction(
                org_id=org.id,
                owner_user_id=pres.id,
                action_type="update_activity",
                title="Due Relative Update",
                action_payload=p_upd,
                payload_sha256=h_upd,
                trigger_type="relative_to_event",
                relative_anchor="session_start",
                offset_minutes=-60,
                run_at=now - timedelta(seconds=10),
                linked_activity_id=act.id,
                linked_session_id=sess2.id,
                expected_activity_version=ver_now,
                status="pending",
            )
            sa_parent = ScheduledAction(
                org_id=org.id,
                owner_user_id=pres.id,
                action_type="update_activity",
                title="Parent Cancel Target",
                action_payload=p_upd,
                payload_sha256=h_upd,
                trigger_type="at_time",
                run_at=now + timedelta(hours=4),
                linked_activity_id=act.id,
                expected_activity_version=ver_now,
                status="pending",
            )
            s.add_all([sa_due, sa_parent])
            await s.flush()
            sa_child = ScheduledAction(
                org_id=org.id,
                owner_user_id=pres.id,
                action_type="update_activity",
                title="Child Waiting Target",
                action_payload=p_upd,
                payload_sha256=h_upd,
                trigger_type="after_schedule",
                depends_on_schedule_id=sa_parent.id,
                delay_minutes=10,
                run_at=None,
                linked_activity_id=act.id,
                expected_activity_version=ver_now,
                status="waiting_parent",
                chain_depth=1,
            )
            s.add(sa_child)
            await s.commit()

        # --- 3a: Lock-order deadlock freedom across concurrent edit + delete_session + sweep + cancel ---
        barrier_a = asyncio.Barrier(4)

        async def _worker_update_act():
            await asyncio.wait_for(barrier_a.wait(), timeout=WAIT_TIMEOUT)
            async with maker() as s:
                from app.schemas.activity import ActivityUpdateRequest

                locked_a = (
                    await s.exec(
                        select(Activity).where(Activity.id == act.id).with_for_update()
                    )
                ).one()
                await ActivityService.apply_activity_update_in_tx(
                    s,
                    activity=locked_a,
                    request=ActivityUpdateRequest(description="Updated desc"),
                )
                await s.commit()

        async def _worker_delete_sess():
            await asyncio.wait_for(barrier_a.wait(), timeout=WAIT_TIMEOUT)
            async with maker() as s:
                await ActivityService.delete_session(s, act.id, sess2.id)

        async def _worker_sweep():
            await asyncio.wait_for(barrier_a.wait(), timeout=WAIT_TIMEOUT)
            await sweep_due_scheduled_actions(session_maker=maker, max_per_tick=5)

        async def _worker_cancel():
            await asyncio.wait_for(barrier_a.wait(), timeout=WAIT_TIMEOUT)
            svc = ScheduledActionService(session_maker=maker)
            try:
                await svc.cancel_for_h5(
                    caller=pres, scheduled_action_id=str(sa_parent.id), expected_edit_rev=1
                )
            except Exception as exc:
                # Acceptable if edit_rev raced with reconcile; MUST NOT be DeadlockDetected!
                assert "deadlock" not in str(exc).lower()

        # All 4 complete cleanly with ZERO PostgreSQL deadlocks!
        await asyncio.gather(
            _worker_update_act(),
            _worker_delete_sess(),
            _worker_sweep(),
            _worker_cancel(),
        )

        # --- 3b: Two concurrent sweep workers claim disjoint rows via SKIP LOCKED ---
        async with maker() as s:
            now = datetime.now(timezone.utc)
            # Clear prior pending rows so we test exactly 4 freshly-seeded due rows
            await s.execute(sa.delete(ScheduledAction))
            acts_skip: list[Activity] = []
            for idx in range(4):
                a_i, s_i = await _seed_activity_with_session(
                    s, org_id=org.id, creator_id=pres.id, title=f"SkipLock {idx}"
                )
                acts_skip.append(a_i)
                v_i = compute_activity_version(a_i, [s_i])
                p_i, h_i = _make_payload_hash_pair(
                    {
                        "type": "publish_activity",
                        "activity_id": a_i.id,
                        "expected_version": v_i,
                        "create_group": False,
                    }
                )
                s.add(
                    ScheduledAction(
                        org_id=org.id,
                        owner_user_id=pres.id,
                        action_type="publish_activity",
                        title=f"Publish SkipLock {idx}",
                        action_payload=p_i,
                        payload_sha256=h_i,
                        trigger_type="at_time",
                        run_at=now - timedelta(seconds=30 - idx),
                        linked_activity_id=a_i.id,
                        expected_activity_version=v_i,
                        status="pending",
                    )
                )
            await s.commit()

        barrier_b = asyncio.Barrier(2)

        async def _claim_two():
            await asyncio.wait_for(barrier_b.wait(), timeout=WAIT_TIMEOUT)
            return await sweep_due_scheduled_actions(session_maker=maker, max_per_tick=2)

        r_w1, r_w2 = await asyncio.gather(_claim_two(), _claim_two())
        assert r_w1["claimed"] + r_w2["claimed"] == 4
        assert r_w1["succeeded"] + r_w2["succeeded"] == 4

        # --- 3c: Stale lease_token fencing aborts cleanly without mutating live owner ---
        async with maker() as s:
            a_f, s_f = await _seed_activity_with_session(
                s, org_id=org.id, creator_id=pres.id, title="Fence Event"
            )
            v_f = compute_activity_version(a_f, [s_f])
            p_f, h_f = _make_payload_hash_pair(
                {
                    "type": "publish_activity",
                    "activity_id": a_f.id,
                    "expected_version": v_f,
                    "create_group": False,
                }
            )
            real_tok = uuid.uuid4()
            stale_tok = uuid.uuid4()
            sa_fence = ScheduledAction(
                org_id=org.id,
                owner_user_id=pres.id,
                action_type="publish_activity",
                title="Fence Publish",
                action_payload=p_f,
                payload_sha256=h_f,
                trigger_type="at_time",
                run_at=datetime.now(timezone.utc) - timedelta(seconds=5),
                linked_activity_id=a_f.id,
                expected_activity_version=v_f,
                status="running",
                lease_token=real_tok,
                leased_until=datetime.now(timezone.utc) + timedelta(seconds=60),
                attempts=1,
            )
            s.add(sa_fence)
            await s.commit()

        res_fenced = await sched_svc_mod.execute_claimed_scheduled_action(
            session_maker=maker,
            sched_id=sa_fence.id,
            lease_token=stale_tok,
        )
        assert res_fenced == "fenced_out"
        async with maker() as s:
            a_after = await s.get(Activity, a_f.id)
            sa_after = await s.get(ScheduledAction, sa_fence.id)
            assert a_after is not None and a_after.status == ActivityStatus.DRAFT
            assert sa_after is not None and sa_after.lease_token == real_tok

        # --- 3d: Inclusive 25-active-schedule cap enforced under concurrent creation ---
        async with maker() as s:
            await s.execute(sa.delete(ScheduledAction))
            a_cap, s_cap = await _seed_activity_with_session(
                s, org_id=org.id, creator_id=pres.id, title="Cap Event", status=ActivityStatus.PUBLISHED
            )
            v_cap = compute_activity_version(a_cap, [s_cap])
            p_cap, h_cap = _make_payload_hash_pair(
                {
                    "type": "update_activity",
                    "activity_id": a_cap.id,
                    "expected_version": v_cap,
                    "patch": {"description": "Cap 25"},
                }
            )
            fut = datetime.now(timezone.utc) + timedelta(hours=5)
            for i in range(24):
                s.add(
                    ScheduledAction(
                        org_id=org.id,
                        owner_user_id=pres.id,
                        action_type="update_activity",
                        title=f"Cap Row {i}",
                        action_payload=p_cap,
                        payload_sha256=h_cap,
                        trigger_type="at_time",
                        run_at=fut + timedelta(minutes=i),
                        linked_activity_id=a_cap.id,
                        expected_activity_version=v_cap,
                        status="pending",
                    )
                )
            await s.commit()

        raw_cap = [
            {
                "type": "schedule_action",
                "title": "Schedule 25th Update",
                "trigger": {"type": "at_time", "run_at": (fut + timedelta(hours=1)).isoformat()},
                "action": {
                    "type": "update_activity",
                    "activity_id": a_cap.id,
                    "expected_version": v_cap,
                    "patch": {"description": "Cap 26"},
                },
            }
        ]
        barrier_d = asyncio.Barrier(2)

        async def _try_create_25th():
            p_id = uuid.uuid4()
            ch = compute_proposal_content_hash(
                proposal_id=p_id, revision=1, org_id=org.id, variant="execute", actions=raw_cap
            )
            await asyncio.wait_for(barrier_d.wait(), timeout=WAIT_TIMEOUT)
            try:
                await execute_approved_proposal(
                    session_maker=maker,
                    caller=pres,
                    proposal_id=p_id,
                    revision=1,
                    org_id=org.id,
                    variant="execute",
                    expected_content_hash=ch,
                    raw_actions=raw_cap,
                )
                return "ok"
            except ProposalExecutionError as exc:
                return f"{exc.status_code}:{exc.code}"

        cap_outcomes = sorted(await asyncio.gather(_try_create_25th(), _try_create_25th()))
        assert cap_outcomes == ["409:schedule_limit_reached", "ok"]
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


# =============================================================================
# 4. Immediate-Bundle Parity, Atomic Core-DB Finalize & Crash Recovery
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_core_db_atomic_finalize_live_effects_and_crash_recovery(
    client, db_session: AsyncSession, v3s1_env, monkeypatch
):
    """Category 4: immediate multi-action parity, scheduled Core-DB + live window, crash recovery."""
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]
    msg_client: MessagingEngineClient = v3s1_env["msg_client"]
    ai_client: AIEngineClient = v3s1_env["ai_client"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="CoreDB Org")
    _, vol_stu = await _seed_user_student(db_session, prefix="vol", name="Volunteer Lin")
    assert vol_stu is not None and vol_stu.id is not None

    act, sess = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Dev Summit", status=ActivityStatus.PUBLISHED
    )
    headers = _user_headers(pres)
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    # 1. Immediate multi-action bundle parity (update_activity + add_session atomically)
    ver0 = compute_activity_version(act, [sess])
    new_s_start = sess.start_time + timedelta(days=1)
    p_imm = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_imm,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): ver0},
        actions=[
            {
                "type": "update_activity",
                "activity_id": act.id,
                "expected_version": ver0,
                "patch": {"description": "Updated Summit Description"},
            },
            {
                "type": "add_session",
                "activity_id": act.id,
                "expected_version": ver0,
                "session": {
                    "session_date": new_s_start.date().isoformat(),
                    "start_time": new_s_start.isoformat(),
                    "end_time": (new_s_start + timedelta(hours=2)).isoformat(),
                    "location": "Auditorium A",
                },
            },
        ],
    )
    r_imm = await client.post(
        f"/api/messaging/assistant/proposals/{p_imm}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_imm.status_code == 200, r_imm.text
    assert len(r_imm.json()["execution_result"]["created_session_ids"]) == 1
    await db_session.refresh(act)
    assert act.description == "Updated Summit Description"

    # 2. Scheduled live attendance window (validated at future resolved_run_at!) + volunteer assign + update_activity
    live_effects_called: list[int] = []

    async def _track_live_effect(effect, **_kw) -> None:
        live_effects_called.append(effect.activity_id)

    monkeypatch.setattr(sched_svc_mod, "run_live_updated_post_effects", _track_live_effect)

    all_sessions = list(
        (await db_session.exec(select(ActivitySession).where(ActivitySession.activity_id == act.id))).all()
    )
    ver1 = compute_activity_version(act, all_sessions)
    event_day_run = sess.start_time - timedelta(minutes=10)

    # Validate future-day live attendance window via /ai-tools/v2/proposals/validate
    ai_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="proposals:validate")
    r_val_live = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {ai_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "schedule_action",
                    "title": "Open Live QR Check-in",
                    "trigger": {"type": "at_time", "run_at": event_day_run.isoformat()},
                    "action": {
                        "type": "create_attendance_window",
                        "activity_id": act.id,
                        "session_id": sess.id,
                        "attendance_mode": "STATIC_QR",
                        "is_live": True,
                        "duration_minutes": 45,
                    },
                }
            ],
        },
    )
    assert r_val_live.status_code == 200, r_val_live.text
    assert r_val_live.json()["valid"] is True

    # Schedule update_activity + assign_session_volunteers and execute via sweep
    p_sch_db = str(uuid.uuid4())
    run_soon = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
    fake_ai.seed_proposal(
        proposal_id=p_sch_db,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): ver1},
        actions=[
            {
                "type": "schedule_action",
                "title": "Update Dev Summit Description",
                "trigger": {"type": "at_time", "run_at": run_soon.isoformat()},
                "action": {
                    "type": "update_activity",
                    "activity_id": act.id,
                    "expected_version": ver1,
                    "patch": {"description": "Scheduled Summit Desc"},
                },
            },
            {
                "type": "schedule_action",
                "title": "Assign Volunteer Lin",
                "trigger": {"type": "at_time", "run_at": (run_soon + timedelta(minutes=5)).isoformat()},
                "action": {
                    "type": "assign_session_volunteers",
                    "activity_id": act.id,
                    "session_id": sess.id,
                    "student_ids": [vol_stu.id],
                },
            },
        ],
    )
    r_sch_db = await client.post(
        f"/api/messaging/assistant/proposals/{p_sch_db}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_sch_db.status_code == 200, r_sch_db.text
    sa_upd_id, sa_vol_id = [uuid.UUID(x) for x in r_sch_db.json()["execution_result"]["scheduled_action_ids"]]

    for sid in (sa_upd_id, sa_vol_id):
        row = await db_session.get(ScheduledAction, sid)
        assert row is not None
        row.run_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db_session.add(row)
    await db_session.flush()

    sw = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw["succeeded"] == 2
    await db_session.refresh(act)
    assert act.description == "Scheduled Summit Desc"
    assert act.id in live_effects_called
    vols = list(
        (
            await db_session.exec(
                select(SessionVolunteer).where(SessionVolunteer.session_id == sess.id)
            )
        ).all()
    )
    assert [v.student_id for v in vols] == [vol_stu.id]

    # 3. Simulated crash between TX2 (`db_committed=True`) and TX3 on publish_activity(create_group=True)
    act_c, sess_c = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Crash Recovery Event", status=ActivityStatus.PUBLISHED
    )
    push_c: list[int] = []

    def _track_push_c(aid: int, _title: str) -> None:
        push_c.append(aid)

    monkeypatch.setattr(sched_svc_mod, "notify_activity_published_background", _track_push_c)
    vc = compute_activity_version(act_c, [sess_c])
    pc, hc = _make_payload_hash_pair(
        {
            "type": "publish_activity",
            "activity_id": act_c.id,
            "expected_version": vc,
            "create_group": True,
        }
    )
    sa_crash = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="publish_activity",
        title="Crash Recovery Publish",
        action_payload=pc,
        payload_sha256=hc,
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        linked_activity_id=act_c.id,
        expected_activity_version=vc,
        status="running",
        lease_token=uuid.uuid4(),
        leased_until=datetime.now(timezone.utc) - timedelta(seconds=5),  # expired lease!
        attempts=1,
        max_attempts=4,
        delivery_progress={"db_committed": True},
    )
    db_session.add(sa_crash)
    await db_session.flush()

    sw_rec = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw_rec["succeeded"] == 1
    await db_session.refresh(sa_crash)
    assert sa_crash.status == "succeeded"
    assert (sa_crash.execution_result or {}).get("group_conversation_id") is not None
    assert push_c == [act_c.id]


# =============================================================================
# 5. `facts_version`, Reconciliation Hooks, `delete_session`, `CANCELLED`,
#    H5 REST (`expected_edit_rev`, `run-now` 202, 404 isolation) & Flag-OFF
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_facts_version_reconciliation_h5_routes_and_feature_flag(
    client, db_session: AsyncSession, v3s1_env, monkeypatch
):
    """Category 5: facts_version, reconcile hooks, H5 REST, management bundle & flag-OFF."""
    fake_msg: V3M2FakeMessagingEngine = v3s1_env["fake_msg"]
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="Reconcile Org")
    other_org, outsider, _ = await _seed_org_and_president(db_session, org_name="Other Org")
    _, stu_reg = await _seed_user_student(db_session, prefix="reg", name="Student Reg")
    assert stu_reg is not None and stu_reg.id is not None

    act, sess1 = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Spring Fair", status=ActivityStatus.DRAFT
    )
    s2_start = sess1.start_time + timedelta(days=1)
    sess2 = ActivitySession(
        activity_id=act.id,
        session_number=2,
        session_date=s2_start.date(),
        start_time=s2_start,
        end_time=s2_start + timedelta(hours=2),
        location="Hall B202",
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(sess2)
    await db_session.flush()
    assert sess2.id is not None

    grp = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres.id, name="Reconcile Group"
    )
    fake_msg.seed_conversation(
        str(grp.conversation_id),
        members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
    )

    headers = _user_headers(pres)
    other_headers = _user_headers(outsider)
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    # --- 1. Flag-OFF gating (`AI_SCHEDULER_SLICE1_ENABLED=False`) ---
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", False)
    ai_val_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="proposals:validate")
    fut_run = (datetime.now(timezone.utc) + timedelta(hours=4)).replace(microsecond=0)
    r_val_off = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {ai_val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "schedule_action",
                    "title": "Flag Off Publish",
                    "trigger": {"type": "at_time", "run_at": fut_run.isoformat()},
                    "action": {
                        "type": "publish_activity",
                        "activity_id": act.id,
                        "expected_version": compute_activity_version(act, [sess1, sess2]),
                        "create_group": False,
                    },
                }
            ],
        },
    )
    assert r_val_off.status_code == 200
    assert r_val_off.json()["valid"] is False
    assert r_val_off.json()["errors"][0]["code"] == "feature_disabled"

    p_off = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_off,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "schedule_action",
                "title": "Flag Off Publish",
                "trigger": {"type": "at_time", "run_at": fut_run.isoformat()},
                "action": {
                    "type": "publish_activity",
                    "activity_id": act.id,
                    "expected_version": compute_activity_version(act, [sess1, sess2]),
                    "create_group": False,
                },
            }
        ],
    )
    r_dec_off = await client.post(
        f"/api/messaging/assistant/proposals/{p_off}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec_off.status_code == 409
    assert r_dec_off.json()["error"] == "feature_disabled"
    # NO failed receipt written when flag is off!
    assert (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == uuid.UUID(p_off))
        )
    ).first() is None

    r_list_off = await client.get("/api/messaging/assistant/scheduled-actions", headers=headers)
    assert r_list_off.status_code == 404
    assert r_list_off.json()["error"] == "feature_disabled"

    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)

    # --- 2. `facts_version` works on DRAFT & ignores signups, reviewers & DRAFT->PUBLISHED ---
    ai_read_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="activities:manage_read")
    r_det = await client.get(
        f"/ai-tools/v2/activities/{act.id}",
        headers={"Authorization": f"Bearer {ai_read_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_det.status_code == 200
    fv_draft = r_det.json()["facts_version"]
    assert fv_draft.startswith("facts-") and len(fv_draft) == len("facts-") + 16
    assert fv_draft == compute_activity_facts_version(act, [sess1, sess2])

    # Publish activity & add a student signup -> facts_version MUST remain identical!
    act.status = ActivityStatus.PUBLISHED
    db_session.add(act)
    db_session.add(
        ActivityRegistration(
            activity_id=act.id,
            student_id=stu_reg.id,
            status=RegistrationStatus.REGISTERED,
        )
    )
    await db_session.flush()
    assert compute_activity_facts_version(act, [sess1, sess2]) == fv_draft

    # --- 3. Seed 3 schedules: versioned update (act-*), activity-linked notice (facts-*), session2-anchored notice ---
    ver_pub = compute_activity_version(act, [sess1, sess2])
    p_all3 = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_all3,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        expected_versions={str(act.id): ver_pub},
        actions=[
            {
                "type": "schedule_action",
                "title": "Update Spring Fair Description",
                "trigger": {"type": "at_time", "run_at": fut_run.isoformat()},
                "action": {
                    "type": "update_activity",
                    "activity_id": act.id,
                    "expected_version": ver_pub,
                    "patch": {"description": "Scheduled desc"},
                },
            },
            {
                "type": "schedule_action",
                "title": "Session 1 Reminder",
                "trigger": {
                    "type": "relative_to_event",
                    "activity_id": act.id,
                    "anchor": "session_start",
                    "session_id": sess1.id,
                    "offset_minutes": -60,
                    "expected_resolved_run_at": (sess1.start_time - timedelta(minutes=60)).isoformat(),
                },
                "action": {
                    "type": "post_group_notice",
                    "conversation_ids": [str(grp.conversation_id)],
                    "text": "Session 1 starts in 1h at Hall B201!",
                    "linked_activity_id": act.id,
                    "expected_facts_version": fv_draft,
                },
            },
            {
                "type": "schedule_action",
                "title": "Session 2 Reminder",
                "trigger": {
                    "type": "relative_to_event",
                    "activity_id": act.id,
                    "anchor": "session_start",
                    "session_id": sess2.id,
                    "offset_minutes": -30,
                    "expected_resolved_run_at": (sess2.start_time - timedelta(minutes=30)).isoformat(),
                },
                "action": {
                    "type": "post_group_notice",
                    "conversation_ids": [str(grp.conversation_id)],
                    "text": "Session 2 starts in 30m!",
                    "linked_activity_id": act.id,
                    "expected_facts_version": fv_draft,
                },
            },
        ],
    )
    r_3 = await client.post(
        f"/api/messaging/assistant/proposals/{p_all3}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_3.status_code == 200, r_3.text
    sa_mut_id, sa_s1_id, sa_s2_id = [
        uuid.UUID(x) for x in r_3.json()["execution_result"]["scheduled_action_ids"]
    ]

    # Set next_attempt_at on sa_s1 so we prove reconcile clears next_attempt_at on shift/pause!
    sa_s1 = await db_session.get(ScheduledAction, sa_s1_id)
    assert sa_s1 is not None
    sa_s1.next_attempt_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    db_session.add(sa_s1)
    await db_session.flush()

    # --- 4. PATCH /api/activities/{id}/reviewers pauses `act-*` mutation WITHOUT pausing `facts-*` notices! ---
    r_rev = await client.patch(
        f"/api/activities/{act.id}/reviewers",
        json={"reviewer_emails": ["reviewer@nuist.edu.cn"]},
        headers=headers,
    )
    assert r_rev.status_code == 200, r_rev.text
    sa_mut = await db_session.get(ScheduledAction, sa_mut_id)
    sa_s1 = await db_session.get(ScheduledAction, sa_s1_id)
    sa_s2 = await db_session.get(ScheduledAction, sa_s2_id)
    assert sa_mut is not None and sa_s1 is not None and sa_s2 is not None
    assert sa_mut.status == "paused_stale" and sa_mut.pause_reason == "activity_changed"
    assert sa_s1.status == "pending"  # NOT falsely paused by reviewer edit!
    assert sa_s2.status == "pending"

    # --- 5. Session time + venue edit shifts relative run_at, clears next_attempt_at & pauses facts-* ---
    shifted_start = sess1.start_time + timedelta(hours=2)
    r_sess_upd = await client.patch(
        f"/api/activities/{act.id}/sessions/{sess1.id}",
        json={
            "session_date": shifted_start.date().isoformat(),
            "start_time": shifted_start.isoformat(),
            "end_time": (shifted_start + timedelta(hours=2)).isoformat(),
            "location": "New Venue D101",
        },
        headers=headers,
    )
    assert r_sess_upd.status_code == 200, r_sess_upd.text
    await db_session.refresh(sa_s1)
    assert sa_s1.run_at == shifted_start - timedelta(minutes=60)
    assert sa_s1.next_attempt_at is None
    assert sa_s1.status == "paused_stale" and sa_s1.pause_reason == "activity_facts_changed"

    # --- 6. DELETE /api/activities/{id}/sessions/{sess2.id} pauses anchored row with anchor_session_deleted ---
    # First resume sa_s2 so it's pending again before deleting sess2
    r_res_s2 = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_s2_id}/resume",
        json={"expected_edit_rev": sa_s2.edit_rev},
        headers=headers,
    )
    assert r_res_s2.status_code == 200, r_res_s2.text
    assert r_res_s2.json()["status"] == "pending"

    r_del_s2 = await client.delete(
        f"/api/activities/{act.id}/sessions/{sess2.id}",
        headers=headers,
    )
    assert r_del_s2.status_code in (200, 204), r_del_s2.text
    await db_session.refresh(sa_s2)
    assert sa_s2.status == "paused_stale"
    assert sa_s2.pause_reason == "anchor_session_deleted"

    # --- 7. H5 REST endpoints: list all statuses, stale expected_edit_rev 409, PATCH, resume, run-now 202, 404 isolation ---
    r_list = await client.get(
        "/api/messaging/assistant/scheduled-actions?limit=50", headers=headers
    )
    assert r_list.status_code == 200, r_list.text
    list_body = r_list.json()
    assert list_body["total"] == 3
    assert len(list_body["items"]) == 3

    # AI-tools v2 list defaults to active statuses & checks schedules:read scope
    ai_sched_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="schedules:read")
    r_ai_list = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/scheduled-actions",
        headers={"Authorization": f"Bearer {ai_sched_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_ai_list.status_code == 200
    assert r_ai_list.json()["total"] == 3

    # Foreign-owner isolation -> 404 scheduled_action_not_found
    r_for = await client.get(
        f"/api/messaging/assistant/scheduled-actions/{sa_s1_id}", headers=other_headers
    )
    assert r_for.status_code == 404
    assert r_for.json()["error"] == "scheduled_action_not_found"

    # Stale expected_edit_rev -> 409 stale_scheduled_action
    await db_session.refresh(sa_s1)
    r_stale = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_s1_id}/resume",
        json={"expected_edit_rev": sa_s1.edit_rev + 99},
        headers=headers,
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"] == "stale_scheduled_action"

    # Resume sa_s1 with updated text -> refreshes expected_facts_version, increments edit_rev
    r_res_s1 = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_s1_id}/resume",
        json={
            "expected_edit_rev": sa_s1.edit_rev,
            "updated_notice_text": "Session 1 moved to New Venue D101!",
        },
        headers=headers,
    )
    assert r_res_s1.status_code == 200, r_res_s1.text
    res_detail = r_res_s1.json()
    assert res_detail["status"] == "pending"
    assert res_detail["pause_reason"] is None
    assert res_detail["edit_rev"] == sa_s1.edit_rev + 1

    # PATCH reschedule with fresh edit_rev
    new_at = (datetime.now(timezone.utc) + timedelta(hours=6)).replace(microsecond=0)
    r_patch = await client.patch(
        f"/api/messaging/assistant/scheduled-actions/{sa_s1_id}",
        json={
            "expected_edit_rev": res_detail["edit_rev"],
            "trigger": {"type": "at_time", "run_at": new_at.isoformat()},
        },
        headers=headers,
    )
    assert r_patch.status_code == 200, r_patch.text
    patch_detail = r_patch.json()
    assert patch_detail["trigger_type"] == "at_time"
    assert patch_detail["edit_rev"] == res_detail["edit_rev"] + 1

    # POST run-now -> 202 Accepted, sets next_attempt_at <= now without mutating run_at or edit_rev!
    nudge_called = 0

    def _fake_nudge(**_kw) -> None:
        nonlocal nudge_called
        nudge_called += 1

    monkeypatch.setattr(sched_svc_mod, "_nudge_due_sweep", _fake_nudge)
    old_run_at = patch_detail["run_at"]
    old_rev = patch_detail["edit_rev"]
    r_now = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_s1_id}/run-now",
        json={"expected_edit_rev": old_rev},
        headers=headers,
    )
    assert r_now.status_code == 202, r_now.text
    now_detail = r_now.json()
    assert now_detail["status"] == "pending"
    assert now_detail["run_at"] == old_run_at
    assert now_detail["edit_rev"] == old_rev
    assert nudge_called == 1
    await db_session.refresh(sa_s1)
    assert sa_s1.next_attempt_at is not None

    # --- 8. Schedule Management Bundle via Personal DM proposal (reschedule + cancel) ---
    p_mgmt = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_mgmt,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "resume_scheduled_action",
                "scheduled_action_id": str(sa_mut_id),
                "expected_edit_rev": sa_mut.edit_rev,
            },
            {
                "type": "cancel_scheduled_action",
                "scheduled_action_id": str(sa_s2_id),
                "expected_edit_rev": sa_s2.edit_rev,
            },
        ],
    )
    r_mgmt = await client.post(
        f"/api/messaging/assistant/proposals/{p_mgmt}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_mgmt.status_code == 200, r_mgmt.text
    assert r_mgmt.json()["execution_result"]["resumed_scheduled_action_ids"] == [str(sa_mut_id)]
    assert r_mgmt.json()["execution_result"]["cancelled_scheduled_action_ids"] == [str(sa_s2_id)]

    # --- 9. ActivityStatus.CANCELLED auto-cancels linked/relative actions + waiting children ---
    sa_mut = await db_session.get(ScheduledAction, sa_mut_id)
    assert sa_mut is not None
    await db_session.refresh(sa_mut)
    assert sa_mut.status == "pending"
    p_ch, h_ch = _make_payload_hash_pair(
        {
            "type": "post_group_notice",
            "conversation_ids": [str(grp.conversation_id)],
            "text": "Child waiting on mut",
            "linked_activity_id": act.id,
            "expected_facts_version": compute_activity_facts_version(act, [sess1]),
        }
    )
    sa_wait_child = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="Waiting Child Notice",
        action_payload=p_ch,
        payload_sha256=h_ch,
        trigger_type="after_schedule",
        depends_on_schedule_id=sa_mut.id,
        delay_minutes=0,
        run_at=None,
        linked_activity_id=act.id,
        status="waiting_parent",
        chain_depth=1,
    )
    db_session.add(sa_wait_child)
    await db_session.flush()

    act.status = ActivityStatus.CANCELLED
    db_session.add(act)
    await db_session.flush()
    await reconcile_scheduled_actions_for_activity_tx(
        db_session, act.id, event_kind="activity_cancelled"
    )
    await db_session.flush()
    await db_session.refresh(sa_mut)
    await db_session.refresh(sa_wait_child)
    assert sa_mut.status == "cancelled" and sa_mut.error_code == "activity_cancelled"
    assert sa_wait_child.status == "cancelled" and sa_wait_child.error_code == "activity_cancelled"


# =============================================================================
# 6. Recursive `exclude_unset=True`, `payload_sha256` JSONB Round-Trip,
#    Partial-Delivery Retry/Resume & Expired-Lease Partial Finish
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_recursive_exclude_unset_payload_hash_partial_delivery_and_lease_expiry(
    client, db_session: AsyncSession, v3s1_env
):
    """Category 6: recursive exclude_unset, JSONB hash round-trip, partial delivery & lease expiry."""
    fake_msg: V3M2FakeMessagingEngine = v3s1_env["fake_msg"]
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]
    msg_client: MessagingEngineClient = v3s1_env["msg_client"]
    ai_client: AIEngineClient = v3s1_env["ai_client"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="Partial Org")
    act, sess = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Hash Event", status=ActivityStatus.PUBLISHED
    )

    # 1. Recursive exclude_unset=True parity for nested UpdateActivityAction & UpdateGroupKnowledgeAction
    fut = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)
    raw_nested_upd = {
        "type": "schedule_action",
        "title": "Nested Update Test",
        "trigger": {"type": "at_time", "run_at": fut.isoformat()},
        "action": {
            "type": "update_activity",
            "activity_id": act.id,
            "expected_version": compute_activity_version(act, [sess]),
            "patch": {"description": "Hall X", "max_participants": None},
        },
    }
    parsed_nested = ScheduleActionAction.model_validate(raw_nested_upd)
    serialized = serialize_v2_action(parsed_nested)
    assert serialized["action"]["patch"] == {"description": "Hall X", "max_participants": None}
    assert "title" not in serialized["action"]["patch"]
    assert "category" not in serialized["action"]["patch"]

    raw_nested_kb = {
        "type": "schedule_action",
        "title": "Nested KB Update",
        "trigger": {"type": "at_time", "run_at": fut.isoformat()},
        "action": {
            "type": "update_group_knowledge",
            "group_id": str(uuid.uuid4()),
            "item_id": 42,
            "statement": "Room updated",
            "activity_id": None,
        },
    }
    parsed_kb = ScheduleActionAction.model_validate(raw_nested_kb)
    ser_kb = serialize_v2_action(parsed_kb)
    assert ser_kb["action"]["activity_id"] is None
    assert "topic" not in ser_kb["action"]
    assert "status" not in ser_kb["action"]

    # 2. Create 3 org groups and approve a scheduled notice to all 3 -> verify JSONB payload_sha256 round-trip
    g1 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group 1")
    g2 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group 2")
    g3 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Group 3")
    for g in (g1, g2, g3):
        fake_msg.seed_conversation(
            str(g.conversation_id),
            members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
        )

    headers = _user_headers(pres)
    dm_id = (
        await client.post("/api/messaging/assistant/personal-dm", headers=headers)
    ).json()["conversation_id"]

    pid = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=pid,
        owner_user_id=pres.id,
        conversation_id=dm_id,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "schedule_action",
                "title": "Send Triple Notice",
                "trigger": {"type": "at_time", "run_at": fut.isoformat()},
                "action": {
                    "type": "post_group_notice",
                    "conversation_ids": [
                        str(g1.conversation_id),
                        str(g2.conversation_id),
                        str(g3.conversation_id),
                    ],
                    "title": "Triple Notice",
                    "text": "Doors open at 6 PM.",
                    "save_as_knowledge": False,
                },
            }
        ],
    )
    r_dec = await client.post(
        f"/api/messaging/assistant/proposals/{pid}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=headers,
    )
    assert r_dec.status_code == 200, r_dec.text
    sa_id = uuid.UUID(r_dec.json()["execution_result"]["scheduled_action_ids"][0])

    # Reload from PostgreSQL JSONB and verify compute_scheduled_payload_hash matches stored payload_sha256!
    sa_row = await db_session.get(ScheduledAction, sa_id)
    assert sa_row is not None
    await db_session.refresh(sa_row)
    assert compute_scheduled_payload_hash(sa_row.action_payload) == sa_row.payload_sha256

    # 3. Partial-delivery retry: 503 on group 3 -> delivers g1 & g2; retry delivers ONLY g3 with exact client_key!
    sa_row.run_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.add(sa_row)
    await db_session.flush()

    fake_msg.fail_send_status[str(g3.conversation_id)] = 503
    sw1 = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw1["retried"] == 1
    await db_session.refresh(sa_row)
    assert sa_row.status == "pending"
    assert sa_row.attempts == 1
    assert set((sa_row.delivery_progress or {}).get("delivered_cids", [])) == {
        str(g1.conversation_id),
        str(g2.conversation_id),
    }
    assert len(fake_msg.sent_messages) == 2

    # Clear 503 and retry -> ONLY group 3 sent (total 3 messages, zero duplicates!), exact v{edit_rev} client_key!
    fake_msg.fail_send_status.pop(str(g3.conversation_id), None)
    sa_row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.add(sa_row)
    await db_session.flush()

    sw2 = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw2["succeeded"] == 1
    assert len(fake_msg.sent_messages) == 3
    g3_msg = [m for m in fake_msg.sent_messages if m["conversation_id"] == str(g3.conversation_id)][0]
    assert g3_msg["client_key"] == f"sched-{sa_row.id}-v{sa_row.edit_rev}-{g3.conversation_id}"

    # 4. Partial-delivery paused_stale resume rejects text edit (`409 delivery_already_started`),
    #    allows plain resume resetting attempts=0, and finishes remaining group!
    fake_msg.sent_messages.clear()
    p_part = {
        "type": "post_group_notice",
        "conversation_ids": [str(g1.conversation_id), str(g2.conversation_id)],
        "text": "Partial resume text",
        "save_as_knowledge": False,
    }
    sa_part = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="Partial Notice Resume",
        action_payload=p_part,
        payload_sha256=compute_scheduled_payload_hash(p_part),
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) + timedelta(hours=2),
        status="paused_stale",
        pause_reason="activity_facts_changed",
        attempts=3,
        max_attempts=4,
        delivery_progress={
            "delivered_cids": [str(g1.conversation_id)],
            "delivered_groups": [
                {
                    "group_id": str(g1.id),
                    "conversation_id": str(g1.conversation_id),
                    "name": g1.name,
                    "message_id": str(uuid.uuid4()),
                    "seq": 101,
                }
            ],
        },
    )
    db_session.add(sa_part)
    await db_session.flush()

    r_edit_block = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_part.id}/resume",
        json={"expected_edit_rev": 1, "updated_notice_text": "Cannot edit mid-delivery"},
        headers=headers,
    )
    assert r_edit_block.status_code == 409
    assert r_edit_block.json()["error"] == "delivery_already_started"

    r_res_ok = await client.post(
        f"/api/messaging/assistant/scheduled-actions/{sa_part.id}/resume",
        json={"expected_edit_rev": 1},
        headers=headers,
    )
    assert r_res_ok.status_code == 200, r_res_ok.text
    await db_session.refresh(sa_part)
    assert sa_part.status == "pending"
    assert sa_part.attempts == 0
    assert sa_part.edit_rev == 2

    # 5. Expired lease at attempts == max_attempts with delivered_cids non-empty -> honest partial succeeded!
    p_exp = {
        "type": "post_group_notice",
        "conversation_ids": [str(g1.conversation_id), str(g2.conversation_id)],
        "text": "Partial expired lease",
        "save_as_knowledge": False,
    }
    sa_exp = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="Expired Lease Notice",
        action_payload=p_exp,
        payload_sha256=compute_scheduled_payload_hash(p_exp),
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        status="running",
        lease_token=uuid.uuid4(),
        leased_until=datetime.now(timezone.utc) - timedelta(seconds=5),
        attempts=4,
        max_attempts=4,
        delivery_progress={
            "delivered_cids": [str(g1.conversation_id)],
            "delivered_groups": [
                {
                    "group_id": str(g1.id),
                    "conversation_id": str(g1.conversation_id),
                    "name": g1.name,
                    "message_id": str(uuid.uuid4()),
                    "seq": 102,
                }
            ],
        },
    )
    db_session.add(sa_exp)
    await db_session.flush()

    sw_exp = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw_exp["succeeded_partial"] == 1
    await db_session.refresh(sa_exp)
    assert sa_exp.status == "succeeded"
    assert sa_exp.executed_at is not None
    assert sa_exp.lease_token is None and sa_exp.leased_until is None
    assert len((sa_exp.execution_result or {}).get("delivered_groups", [])) == 1
    assert len((sa_exp.execution_result or {}).get("failed_groups", [])) == 1
    assert sa_exp.execution_result["failed_groups"][0]["error_code"] == "max_attempts_exceeded"


# =============================================================================
# 7. AI-Offline Resilience, Poison-Safe DM Outbox (`404 force_resync`),
#    5th Member Request (`ScheduleActionRequestPayload`) & Revocation Fail-Closed
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_ai_offline_resilience_outbox_recovery_and_member_request_handoff(
    client, db_session: AsyncSession, v3s1_env
):
    """Category 7: AI-offline execution, poison-safe outbox + 404 resync, 5th member request & revocation."""
    fake_msg: V3M2FakeMessagingEngine = v3s1_env["fake_msg"]
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]
    msg_client: MessagingEngineClient = v3s1_env["msg_client"]
    ai_client: AIEngineClient = v3s1_env["ai_client"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="Handoff Org")
    member, member_stu = await _seed_user_student(db_session, prefix="mem", name="Member Sara")
    assert member_stu is not None and member_stu.id is not None
    # Give member org membership + activity.edit (so they can use Personal DM) but NOT activity.publish!
    member_role = OrganizationRole(
        student_id=member_stu.id,
        org_id=org.id,
        role=OrgRole.MEMBER,
        is_active=True,
    )
    db_session.add(member_role)
    await db_session.flush()
    db_session.add(
        OrganizationPowerGrant(
            org_id=org.id,
            student_id=member_stu.id,
            power=POWER_ACTIVITY_EDIT,
            granted_by=pres.id,
        )
    )
    await db_session.flush()

    pres_headers = _user_headers(pres)
    mem_headers = _user_headers(member)
    pres_dm = (
        await client.post("/api/messaging/assistant/personal-dm", headers=pres_headers)
    ).json()["conversation_id"]
    mem_dm = (
        await client.post("/api/messaging/assistant/personal-dm", headers=mem_headers)
    ).json()["conversation_id"]

    act, sess = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Member Requested Publish"
    )
    grp = await _seed_org_group(
        db_session, org_id=org.id, creator_id=pres.id, name="Handoff Group"
    )
    fake_msg.seed_conversation(
        str(grp.conversation_id),
        members=[{"kind": "human", "sub": pres.id, "role": "manager"}],
    )

    # --- 1. 5th Member Request (`ScheduleActionRequestPayload`) P1 -> P2 -> President approves ---
    fut = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)
    act_ver = compute_activity_version(act, [sess])
    p1_id = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p1_id,
        owner_user_id=member.id,
        conversation_id=mem_dm,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Please schedule publishing for tomorrow morning.",
                "requested_action": {
                    "type": "schedule_action",
                    "title": "Publish Member Requested Event",
                    "trigger": {"type": "at_time", "run_at": fut.isoformat()},
                    "action": {
                        "type": "publish_activity",
                        "activity_id": act.id,
                        "expected_version": act_ver,
                        "create_group": False,
                    },
                },
            }
        ],
    )
    r_p1 = await client.post(
        f"/api/messaging/assistant/proposals/{p1_id}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=mem_headers,
    )
    assert r_p1.status_code == 200, r_p1.text
    p2_id = r_p1.json()["execution_result"]["handed_off_proposal_id"]
    assert p2_id is not None

    # President approves P2 -> creates scheduled_action with requested_by_user_id = member.id!
    r_p2 = await client.post(
        f"/api/messaging/assistant/proposals/{p2_id}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=pres_headers,
    )
    assert r_p2.status_code == 200, r_p2.text
    sa_req_id = uuid.UUID(r_p2.json()["execution_result"]["scheduled_action_ids"][0])
    sa_req = await db_session.get(ScheduledAction, sa_req_id)
    assert sa_req is not None
    assert sa_req.owner_user_id == pres.id
    assert sa_req.requested_by_user_id == member.id

    # --- 2. AI-offline resilience: execute due schedule while ai_client=None! ---
    sa_req.run_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.add(sa_req)
    await db_session.flush()

    sw_offline = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=None,  # AI Engine completely offline!
    )
    assert sw_offline["succeeded"] == 1
    await db_session.refresh(act)
    await db_session.refresh(sa_req)
    assert act.status == ActivityStatus.PUBLISHED
    assert sa_req.status == "succeeded"

    # Both owner and requester DM events queued with dm_notified_at IS NULL
    evts = list(
        (
            await db_session.exec(
                select(ScheduledActionEvent).where(
                    ScheduledActionEvent.scheduled_action_id == sa_req.id,
                    ScheduledActionEvent.notify_dm == True,  # noqa: E712
                )
            )
        ).all()
    )
    assert {e.recipient_user_id for e in evts} == {pres.id, member.id}
    assert all(e.dm_notified_at is None for e in evts)

    # --- 3. Poison-safe DM outbox + 404 force_resync recovery + owner vs requester payload privacy ---
    # Inject a poison older event (503) for a third user AND a first-attempt 404 on President's DM!
    _, poison_user, _ = await _seed_org_and_president(db_session, org_name="Poison Org")
    p_pois, h_pois = _make_payload_hash_pair(
        {"type": "publish_activity", "activity_id": act.id, "expected_version": act_ver, "create_group": False}
    )
    sa_pois = ScheduledAction(
        org_id=org.id,
        owner_user_id=poison_user.id,
        action_type="publish_activity",
        title="Poison Event",
        action_payload=p_pois,
        payload_sha256=h_pois,
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(hours=1),
        status="failed",
        executed_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db_session.add(sa_pois)
    await db_session.flush()
    evt_poison = ScheduledActionEvent(
        scheduled_action_id=sa_pois.id,
        recipient_user_id=poison_user.id,
        event_type="failed",
        edit_rev=1,
        to_status="failed",
        detail={"headline": "Poison", "body": "Always 503", "severity": "error"},
        notify_dm=True,
        created_at=datetime.now(timezone.utc) - timedelta(minutes=30),
    )
    db_session.add(evt_poison)
    await db_session.flush()

    fake_ai.fail_notify_for_user[poison_user.id] = [(503, "unavailable")]
    fake_ai.fail_notify_for_user[pres.id] = [(404, "personal_dm_not_found")]
    puts_before = fake_ai.personal_dm_put_count.get(pres.id, 0)

    out_res = await sweep_unsynced_scheduled_action_notifications(
        ai_client=ai_client,
        engine_client=msg_client,
        session_maker=core_database.async_session_maker,
    )
    assert out_res["retried"] == 1  # poison user isolated & backed off
    assert out_res["resynced_404"] == 1  # president 404 triggered force_resync!
    assert out_res["sent"] == 2  # BOTH president AND member delivered past poison row!
    assert fake_ai.personal_dm_put_count.get(pres.id, 0) == puts_before + 1

    # Verify owner got scheduled_action_id while requester got informational-only (no scheduled_action_id, suggestions=[])
    pres_notif = next(n for n in fake_ai.notifications_received if n["user_id"] == pres.id)
    mem_notif = next(n for n in fake_ai.notifications_received if n["user_id"] == member.id)
    assert pres_notif["scheduled_action_id"] == str(sa_req.id)
    assert mem_notif.get("scheduled_action_id") is None
    assert mem_notif["suggestions"] == []

    # --- 4. Messaging demotion & Core permission revocation fail closed at fire time ---
    fake_msg.sent_messages.clear()
    p_dem, h_dem = _make_payload_hash_pair(
        {
            "type": "post_group_notice",
            "conversation_ids": [str(grp.conversation_id)],
            "text": "Should fail after demotion",
            "save_as_knowledge": False,
        }
    )
    sa_dem = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="Demoted Notice",
        action_payload=p_dem,
        payload_sha256=h_dem,
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(seconds=5),
        status="pending",
    )
    db_session.add(sa_dem)
    await db_session.flush()

    # Demote President in Messaging from manager -> member
    fake_msg.set_member_role_direct(str(grp.conversation_id), pres.id, "member")
    sw_dem = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw_dem["failed"] == 1
    await db_session.refresh(sa_dem)
    assert sa_dem.status == "failed"
    assert sa_dem.error_code == "not_group_leader"
    assert fake_msg.sent_messages == []

    # Revoke President's org role -> Core-DB action fails closed with permission_denied
    act_rev, sess_rev = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Revoked Publish"
    )
    v_rev = compute_activity_version(act_rev, [sess_rev])
    p_rev, h_rev = _make_payload_hash_pair(
        {
            "type": "publish_activity",
            "activity_id": act_rev.id,
            "expected_version": v_rev,
            "create_group": False,
        }
    )
    sa_rev = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="publish_activity",
        title="Revoked Publish",
        action_payload=p_rev,
        payload_sha256=h_rev,
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(seconds=5),
        linked_activity_id=act_rev.id,
        expected_activity_version=v_rev,
        status="pending",
    )
    db_session.add(sa_rev)
    await db_session.flush()

    pres_role = (
        await db_session.exec(
            select(OrganizationRole).where(
                OrganizationRole.org_id == org.id,
                OrganizationRole.role == OrgRole.PRESIDENT,
            )
        )
    ).first()
    assert pres_role is not None
    pres_role.is_active = False
    db_session.add(pres_role)
    await db_session.flush()

    sw_rev = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw_rev["failed"] == 1
    await db_session.refresh(act_rev)
    await db_session.refresh(sa_rev)
    assert act_rev.status == ActivityStatus.DRAFT
    assert sa_rev.status == "failed"
    assert sa_rev.error_code == "permission_denied"


# =============================================================================
# 8. Hardening Regressions: Flag-Off P1 Handoff, KB Update Parity, Transient
#    Preflight Abort, KB Sync Warning, H5 Cleared Title & Cloned `facts_version`
# =============================================================================


@pytest.mark.asyncio
async def test_v3_s1b_hardening_preflight_kb_parity_flag_off_handoff_and_title_clear(
    client, db_session: AsyncSession, v3s1_env, monkeypatch
):
    """Verify edge cases across flag-off P1 handoff, KB update, preflight abort, H5 title clear & clone."""
    fake_msg: V3M2FakeMessagingEngine = v3s1_env["fake_msg"]
    fake_ai: V3S1FakeAIEngine = v3s1_env["fake_ai"]
    msg_client: MessagingEngineClient = v3s1_env["msg_client"]
    ai_client: AIEngineClient = v3s1_env["ai_client"]

    org, pres, _ = await _seed_org_and_president(db_session, org_name="Harden Org")
    member, member_stu = await _seed_user_student(db_session, prefix="hmem", name="Member Omar")
    assert member_stu is not None and member_stu.id is not None
    db_session.add(
        OrganizationRole(
            student_id=member_stu.id,
            org_id=org.id,
            role=OrgRole.MEMBER,
            is_active=True,
        )
    )
    await db_session.flush()
    db_session.add(
        OrganizationPowerGrant(
            org_id=org.id,
            student_id=member_stu.id,
            power=POWER_GROUP_NOTICE_SEND,
            granted_by=pres.id,
        )
    )
    await db_session.flush()

    act, sess = await _seed_activity_with_session(
        db_session, org_id=org.id, creator_id=pres.id, title="Hardening Event"
    )
    g1 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Harden G1")
    g2 = await _seed_org_group(db_session, org_id=org.id, creator_id=pres.id, name="Harden G2")
    fake_msg.seed_conversation(
        str(g1.conversation_id),
        members=[
            {"kind": "human", "sub": pres.id, "role": "manager"},
            {"kind": "human", "sub": member.id, "role": "manager"},
        ],
    )
    fake_msg.seed_conversation(
        str(g2.conversation_id),
        members=[
            {"kind": "human", "sub": pres.id, "role": "manager"},
            {"kind": "human", "sub": member.id, "role": "member"},
        ],
    )

    pres_headers = _user_headers(pres)
    mem_headers = _user_headers(member)
    pres_dm = (
        await client.post("/api/messaging/assistant/personal-dm", headers=pres_headers)
    ).json()["conversation_id"]
    mem_dm = (
        await client.post("/api/messaging/assistant/personal-dm", headers=mem_headers)
    ).json()["conversation_id"]

    fut = (datetime.now(timezone.utc) + timedelta(hours=3)).replace(microsecond=0)

    # 1. Flag-off P1 member-request handoff -> 409 feature_disabled + NO failed receipt,
    #    and /ai-tools/v2/orgs/{id}/scheduled-actions -> 404 feature_disabled!
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", False)
    p_p1_off = str(uuid.uuid4())
    fake_ai.seed_proposal(
        proposal_id=p_p1_off,
        owner_user_id=member.id,
        conversation_id=mem_dm,
        org_id=org.id,
        revision=1,
        allowed_variants=["execute"],
        preferred_variant="execute",
        actions=[
            {
                "type": "submit_president_request",
                "reason": "Please publish later.",
                "requested_action": {
                    "type": "schedule_action",
                    "title": "Flag Off Member Request",
                    "trigger": {"type": "at_time", "run_at": fut.isoformat()},
                    "action": {
                        "type": "publish_activity",
                        "activity_id": act.id,
                        "expected_version": compute_activity_version(act, [sess]),
                        "create_group": False,
                    },
                },
            }
        ],
    )
    r_p1_off = await client.post(
        f"/api/messaging/assistant/proposals/{p_p1_off}/decisions",
        json={"revision": 1, "decision": "approve", "variant": "execute"},
        headers=mem_headers,
    )
    assert r_p1_off.status_code == 409
    assert r_p1_off.json()["error"] == "feature_disabled"
    assert (
        await db_session.exec(
            select(AIApprovalReceipt).where(AIApprovalReceipt.proposal_id == uuid.UUID(p_p1_off))
        )
    ).first() is None

    ai_sched_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="schedules:read")
    r_ai_off = await client.get(
        f"/ai-tools/v2/orgs/{org.id}/scheduled-actions",
        headers={"Authorization": f"Bearer {ai_sched_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_ai_off.status_code == 404
    assert r_ai_off.json()["error"] == "feature_disabled"
    monkeypatch.setattr(settings, "AI_SCHEDULER_SLICE1_ENABLED", True)

    # 2. Scheduled notice member-request eligibility:
    #    - Member has group_notice.send + manager on g1 -> already_authorized
    #    - Member has group_notice.send + non-manager on g2 -> valid (allowed to request President!)
    ai_val_tok = _mint_ai_jwt(v3s1_env["ai_priv"], scope="proposals:validate")
    r_already = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {ai_val_tok}", "X-Campusly-Actor-Id": member.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "submit_president_request",
                    "reason": "Send in G1",
                    "requested_action": {
                        "type": "schedule_action",
                        "title": "Notice in G1",
                        "trigger": {"type": "at_time", "run_at": fut.isoformat()},
                        "action": {
                            "type": "post_group_notice",
                            "conversation_ids": [str(g1.conversation_id)],
                            "text": "Hello G1",
                        },
                    },
                }
            ],
        },
    )
    assert r_already.status_code == 200
    assert r_already.json()["valid"] is False
    assert any(e["code"] == "already_authorized" for e in r_already.json()["errors"])

    r_need_pres = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {ai_val_tok}", "X-Campusly-Actor-Id": member.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "submit_president_request",
                    "reason": "Send in G2 where I am not manager",
                    "requested_action": {
                        "type": "schedule_action",
                        "title": "Notice in G2",
                        "trigger": {"type": "at_time", "run_at": fut.isoformat()},
                        "action": {
                            "type": "post_group_notice",
                            "conversation_ids": [str(g2.conversation_id)],
                            "text": "Hello G2",
                        },
                    },
                }
            ],
        },
    )
    assert r_need_pres.status_code == 200
    assert r_need_pres.json()["valid"] is True

    # 3. Cloned activity dry-run hydrates `facts_version`
    r_clone = await client.post(
        "/ai-tools/v2/proposals/validate",
        headers={"Authorization": f"Bearer {ai_val_tok}", "X-Campusly-Actor-Id": pres.id},
        json={
            "org_id": org.id,
            "actions": [
                {
                    "type": "create_activity_bundle",
                    "title": "Cloned Event",
                    "activity_type": "WORKSHOP",
                    "cloned_from_activity_id": act.id,
                    "sessions": [],
                }
            ],
        },
    )
    assert r_clone.status_code == 200
    cloned_ents = r_clone.json()["hydrated_entities"]["activities"]
    assert len(cloned_ents) == 1
    assert cloned_ents[0]["facts_version"] == compute_activity_facts_version(act, [sess])

    # 4. Scheduled `update_group_knowledge` sends `author_sub`, parses `item.id` + `closed_conflict_ids`,
    #    and populates `delivered_groups`!
    kb_payload = {
        "type": "update_group_knowledge",
        "group_id": str(g1.id),
        "item_id": 77,
        "statement": "Updated venue details",
    }
    sa_kb = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="update_group_knowledge",
        title="Update G1 Knowledge",
        action_payload=kb_payload,
        payload_sha256=compute_scheduled_payload_hash(kb_payload),
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        status="pending",
    )
    db_session.add(sa_kb)
    await db_session.flush()

    sw_kb = await sweep_due_scheduled_actions(
        session_maker=core_database.async_session_maker,
        engine_client=msg_client,
        ai_client=ai_client,
    )
    assert sw_kb["succeeded"] == 1
    await db_session.refresh(sa_kb)
    assert sa_kb.status == "succeeded"
    assert len(fake_ai.knowledge_patch_calls) == 1
    assert fake_ai.knowledge_patch_calls[0]["body"]["author_sub"] == f"human:{pres.id}"
    kb_res = sa_kb.execution_result or {}
    assert len(kb_res["delivered_groups"]) == 1
    assert kb_res["delivered_groups"][0]["group_id"] == str(g1.id)
    assert kb_res["knowledge_item_ids"] == [kb_res["delivered_groups"][0]["knowledge_item_id"]]
    # Verify `attempted` event was recorded in TX1!
    kb_events = list(
        (
            await db_session.exec(
                select(ScheduledActionEvent).where(
                    ScheduledActionEvent.scheduled_action_id == sa_kb.id
                )
            )
        ).all()
    )
    assert any(e.event_type == "attempted" and e.notify_dm is False for e in kb_events)

    # 5. Two-group notice with 503 pre-flight on g2 -> ZERO sends to g1, backs off, and on
    #    exhaustion fails with BOTH groups populated in failed_groups!
    fake_msg.sent_messages.clear()
    p_pre = {
        "type": "post_group_notice",
        "conversation_ids": [str(g1.conversation_id), str(g2.conversation_id)],
        "title": "Optional Title",
        "text": "Should not send while g2 preflight is 503",
        "save_as_knowledge": False,
    }
    sa_pre = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="Preflight Abort Test",
        action_payload=p_pre,
        payload_sha256=compute_scheduled_payload_hash(p_pre),
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) + timedelta(hours=2),
        status="pending",
        max_attempts=2,
    )
    db_session.add(sa_pre)
    await db_session.flush()

    # 6. H5 PATCH clearing optional notice title via "" normalizes cleanly to None (not 422)!
    r_clr = await client.patch(
        f"/api/messaging/assistant/scheduled-actions/{sa_pre.id}",
        json={"expected_edit_rev": 1, "updated_notice_title": ""},
        headers=pres_headers,
    )
    assert r_clr.status_code == 200, r_clr.text
    assert r_clr.json()["action_payload"]["title"] is None

    # Now make sa_pre due and inject 503 member lookup on g2
    await db_session.refresh(sa_pre)
    sa_pre.run_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.add(sa_pre)
    await db_session.flush()
    fake_msg.fail_member_lookup_status[str(g2.conversation_id)] = 503
    try:
        # Attempt 1 -> retries with ZERO sends to g1
        sw_p1 = await sweep_due_scheduled_actions(
            session_maker=core_database.async_session_maker,
            engine_client=msg_client,
            ai_client=ai_client,
        )
        assert sw_p1["retried"] == 1
        assert fake_msg.sent_messages == []

        # Attempt 2 (final attempt) -> fails with BOTH groups listed in failed_groups and zero sends!
        await db_session.refresh(sa_pre)
        sa_pre.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db_session.add(sa_pre)
        await db_session.flush()
        sw_p2 = await sweep_due_scheduled_actions(
            session_maker=core_database.async_session_maker,
            engine_client=msg_client,
            ai_client=ai_client,
        )
        assert sw_p2["failed"] == 1
        assert fake_msg.sent_messages == []
        await db_session.refresh(sa_pre)
        assert sa_pre.status == "failed"
        assert len((sa_pre.execution_result or {}).get("failed_groups", [])) == 2
    finally:
        fake_msg.fail_member_lookup_status.pop(str(g2.conversation_id), None)

    # 7. Notice save_as_knowledge 503 surfaces warning summary & severity
    p_kbfail = {
        "type": "post_group_notice",
        "conversation_ids": [str(g1.conversation_id)],
        "text": "Notice whose KB sync fails",
        "save_as_knowledge": True,
    }
    sa_kbf = ScheduledAction(
        org_id=org.id,
        owner_user_id=pres.id,
        action_type="post_group_notice",
        title="KB Sync Fail Notice",
        action_payload=p_kbfail,
        payload_sha256=compute_scheduled_payload_hash(p_kbfail),
        trigger_type="at_time",
        run_at=datetime.now(timezone.utc) - timedelta(seconds=5),
        status="pending",
    )
    db_session.add(sa_kbf)
    await db_session.flush()

    fake_ai.fail_knowledge_create_groups.add(str(g1.id))
    try:
        sw_kbf = await sweep_due_scheduled_actions(
            session_maker=core_database.async_session_maker,
            engine_client=msg_client,
            ai_client=ai_client,
        )
        assert sw_kbf["succeeded_partial"] == 1
        await db_session.refresh(sa_kbf)
        assert sa_kbf.status == "succeeded"
        assert sa_kbf.error_code == "knowledge_sync_failed"
        assert "Knowledge sync failed for 1 group(s)." in (sa_kbf.execution_result or {})["summary"]
    finally:
        fake_ai.fail_knowledge_create_groups.discard(str(g1.id))

