"""Real-PostgreSQL & NullPool concurrency tests for V3-M1a Core Org Members, Dynamic Power Grants & PermissionService v3."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError as PydanticValidationError
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.activity import Activity
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    Department,
    OrgRole,
    UserType,
)
from app.models.messaging import AIPersonalDm
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import compute_proposal_content_hash
from app.schemas.organization import (
    OrgMemberAddRequest,
    OrgMemberPowersReplaceRequest,
    OrgMemberUpdateRequest,
)
from app.services.permission_service import (
    ALL_FULL_ORG_POWERS,
    ALL_OPERATIONAL_POWERS,
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ATTENDANCE_MANAGE,
    POWER_ATTENDANCE_READ_STATS,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_REGISTRATION_READ,
    POWER_REGISTRATION_REVIEW,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)
from app.services.personal_assistant_executor import (
    ProposalExecutionError,
    execute_approved_proposal,
)
from app.services.power_catalog import (
    POWER_CATALOG,
    POWER_PRESETS,
    compute_effective_org_powers,
    expand_implied_powers,
    is_valid_operational_power,
)
from tests.migrations import downgrade, migrate
from tests.test_ai.test_ai_tools_api import (
    _mint_ai_jwt,
    ai_tools_env,  # noqa: F401
)
from tests.test_ai.test_v2_personal_assistant_and_concurrency import (
    v2_env,  # noqa: F401
)

WAIT_TIMEOUT = 5.0


def _auth_header(user: User, student: Student | None = None) -> dict[str, str]:
    payload: dict[str, object] = {"sub": user.id}
    if student is not None and student.id is not None:
        payload["student_id"] = student.id
    return {"Authorization": f"Bearer {create_access_token(payload)}"}


async def _mk_user(
    session: AsyncSession,
    *,
    name: str,
    user_type: UserType = UserType.STUDENT,
    university_id: str | None = None,
    department: Department = Department.CST,
    year: int = 3,
    is_active: bool = True,
) -> tuple[User, Student | None]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name=name,
        user_type=user_type,
        is_active=is_active,
    )
    session.add(user)
    await session.flush()
    student = None
    if user_type == UserType.STUDENT:
        student = Student(
            user_id=uid,
            student_id=university_id or f"STU-{uid[:8]}",
            department=department,
            year=year,
        )
        session.add(student)
        await session.flush()
    return user, student


# =============================================================================
# 1. Migration Upgrade from f3a9c2e4b718 -> a9d4e7c2f510 (Real PostgreSQL)
# =============================================================================


def test_v3_migration_upgrade_legacy_vp_dedupe_constraints_and_downgrade_guard(postgres_url):
    """Verify real PG upgrade from f3a9c2e4b718: legacy VICE_PRESIDENT, dedupe, indexes, multi-president, downgrade guard."""
    schema = f"v3_mig_{uuid.uuid4().hex}"
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    try:
        with engine.connect() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            conn.execute(text(f'SET search_path TO "{schema}"'))
            conn.commit()

            # 1. Upgrade to V2 head f3a9c2e4b718
            migrate(conn, "f3a9c2e4b718")
            tables_before = set(inspect(conn).get_table_names(schema=schema))
            assert "organization_power_grants" not in tables_before
            cols_before = {c["name"] for c in inspect(conn).get_columns("organization_roles", schema=schema)}
            assert "display_title" not in cols_before

            # 2. Seed test users, students, org, and legacy rows before upgrading to V3
            org_id = conn.execute(
                text("INSERT INTO organizations (name, is_active) VALUES ('Legacy Org', true) RETURNING id")
            ).scalar_one()

            def _seed_student(tag: str) -> tuple[str, int]:
                uid = str(uuid.uuid4())
                conn.execute(
                    text(
                        "INSERT INTO users (id, email, password_hash, name, user_type, is_active, email_verified) "
                        "VALUES (:id, :email, 'x', :name, 'STUDENT', true, true)"
                    ),
                    {"id": uid, "email": f"{tag}_{uid[:6]}@nuist.edu.cn", "name": tag},
                )
                sid = conn.execute(
                    text(
                        "INSERT INTO students (user_id, student_id, department, year) "
                        "VALUES (:uid, :stid, 'CST', 3) RETURNING id"
                    ),
                    {"uid": uid, "stid": f"STU-{tag}-{uid[:6]}"},
                ).scalar_one()
                return uid, int(sid)

            _, sid_vp_only = _seed_student("vp_only")
            _, sid_vp_conflict = _seed_student("vp_conflict")
            _, sid_vp_inactive = _seed_student("vp_inactive")
            _, sid_dup_member = _seed_student("dup_member")
            _, sid_pres_1 = _seed_student("pres_1")
            _, sid_pres_2 = _seed_student("pres_2")

            now = datetime.now(timezone.utc)
            older = now - timedelta(days=5)
            newer = now - timedelta(days=1)

            # 2a. Legacy active VICE_PRESIDENT alone
            conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'VICE_PRESIDENT', false, :ts, true)"
                ),
                {"sid": sid_vp_only, "oid": org_id, "ts": older},
            )
            # 2b. Legacy active VICE_PRESIDENT + existing active MEMBER for same (org, student)
            conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'MEMBER', false, :ts1, true), "
                    "       (:sid, :oid, 'VICE_PRESIDENT', false, :ts2, true)"
                ),
                {"sid": sid_vp_conflict, "oid": org_id, "ts1": older, "ts2": newer},
            )
            # 2c. Inactive historical VICE_PRESIDENT row (stays untouched)
            conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active, deactivated_at) "
                    "VALUES (:sid, :oid, 'VICE_PRESIDENT', false, :ts, false, :ts)"
                ),
                {"sid": sid_vp_inactive, "oid": org_id, "ts": older},
            )
            # 2d. Duplicate active MEMBER rows: 3 rows with NULL, older, and newer assigned_at + tie-break id DESC
            dup_id_null = conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'MEMBER', false, NULL, true) RETURNING id"
                ),
                {"sid": sid_dup_member, "oid": org_id},
            ).scalar_one()
            dup_id_old = conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'MEMBER', false, :ts, true) RETURNING id"
                ),
                {"sid": sid_dup_member, "oid": org_id, "ts": older},
            ).scalar_one()
            dup_id_new_1 = conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'MEMBER', false, :ts, true) RETURNING id"
                ),
                {"sid": sid_dup_member, "oid": org_id, "ts": newer},
            ).scalar_one()
            dup_id_new_2 = conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:sid, :oid, 'MEMBER', false, :ts, true) RETURNING id"
                ),
                {"sid": sid_dup_member, "oid": org_id, "ts": newer},
            ).scalar_one()
            # 2e. Two active real PRESIDENTs in the same org (must BOTH remain active!)
            conn.execute(
                text(
                    "INSERT INTO organization_roles (student_id, org_id, role, is_acting, assigned_at, is_active) "
                    "VALUES (:s1, :oid, 'PRESIDENT', false, :ts, true), "
                    "       (:s2, :oid, 'PRESIDENT', false, :ts, true)"
                ),
                {"s1": sid_pres_1, "s2": sid_pres_2, "oid": org_id, "ts": older},
            )
            conn.commit()

            # 3. Upgrade to V3 head a9d4e7c2f510
            migrate(conn, "a9d4e7c2f510")
            tables_after = set(inspect(conn).get_table_names(schema=schema))
            assert "organization_power_grants" in tables_after
            cols_after = {c["name"] for c in inspect(conn).get_columns("organization_roles", schema=schema)}
            assert "display_title" in cols_after

            # PG enum value 'VICE_PRESIDENT' remains intact
            enum_vals = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT e.enumlabel FROM pg_enum e "
                        "JOIN pg_type t ON e.enumtypid = t.oid "
                        "JOIN pg_namespace n ON n.oid = t.typnamespace "
                        "WHERE n.nspname = :schema AND t.typname = 'orgrole'"
                    ),
                    {"schema": schema},
                ).all()
            }
            assert "VICE_PRESIDENT" in enum_vals

            # Verify vp_only converted to MEMBER with display_title='Vice President' and 0 power grants
            vp_only_rows = conn.execute(
                text(
                    "SELECT role::text, is_acting, is_active, display_title "
                    "FROM organization_roles WHERE student_id = :sid"
                ),
                {"sid": sid_vp_only},
            ).all()
            assert vp_only_rows == [("MEMBER", False, True, "Vice President")]

            # Verify vp_conflict kept active MEMBER with display_title='Vice President' and deactivated VP row
            vp_conflict_rows = conn.execute(
                text(
                    "SELECT role::text, is_active, display_title, deactivated_at IS NOT NULL "
                    "FROM organization_roles WHERE student_id = :sid ORDER BY id ASC"
                ),
                {"sid": sid_vp_conflict},
            ).all()
            assert vp_conflict_rows == [
                ("MEMBER", True, "Vice President", False),
                ("VICE_PRESIDENT", False, None, True),
            ]

            # Verify inactive historical VP untouched
            vp_inact_rows = conn.execute(
                text(
                    "SELECT role::text, is_active, display_title "
                    "FROM organization_roles WHERE student_id = :sid"
                ),
                {"sid": sid_vp_inactive},
            ).all()
            assert vp_inact_rows == [("VICE_PRESIDENT", False, None)]

            # Verify duplicate active MEMBER rows kept ONLY newest (assigned_at DESC NULLS LAST, id DESC)
            dup_rows = conn.execute(
                text(
                    "SELECT id, is_active FROM organization_roles "
                    "WHERE student_id = :sid ORDER BY id ASC"
                ),
                {"sid": sid_dup_member},
            ).all()
            assert dup_rows == [
                (dup_id_null, False),
                (dup_id_old, False),
                (dup_id_new_1, False),
                (dup_id_new_2, True),
            ]

            # Verify BOTH real presidents remain active (no single-real-president unique index!)
            active_pres_count = conn.execute(
                text(
                    "SELECT count(*) FROM organization_roles "
                    "WHERE org_id = :oid AND role = 'PRESIDENT' AND is_acting = false AND is_active = true"
                ),
                {"oid": org_id},
            ).scalar_one()
            assert active_pres_count == 2

            # Verify 0 operational power grants were auto-created on migration
            assert (
                conn.execute(text("SELECT count(*) FROM organization_power_grants")).scalar_one()
                == 0
            )

            # Verify required indexes exist
            org_role_indexes = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = :schema AND tablename = 'organization_roles'"
                    ),
                    {"schema": schema},
                ).all()
            }
            assert "uq_org_roles_active_student_role" in org_role_indexes
            assert "uq_org_roles_single_real_president" not in org_role_indexes

            grant_indexes = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = :schema AND tablename = 'organization_power_grants'"
                    ),
                    {"schema": schema},
                ).all()
            }
            assert {
                "uq_org_power_grants_active",
                "idx_org_power_grants_student_org_active",
                "idx_org_power_grants_org_audit",
            }.issubset(grant_indexes)

            # Verify partial unique index rejects duplicate active role, allows inactive history
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO organization_roles (student_id, org_id, role, is_acting, is_active) "
                        "VALUES (:sid, :oid, 'MEMBER', false, true)"
                    ),
                    {"sid": sid_vp_only, "oid": org_id},
                )
            conn.rollback()

            # Verify uq_org_power_grants_active rejects duplicate active grant, allows after revoke
            conn.execute(
                text(
                    "INSERT INTO organization_power_grants (org_id, student_id, power) "
                    "VALUES (:oid, :sid, 'attendance.manage')"
                ),
                {"oid": org_id, "sid": sid_vp_only},
            )
            conn.commit()
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO organization_power_grants (org_id, student_id, power) "
                        "VALUES (:oid, :sid, 'attendance.manage')"
                    ),
                    {"oid": org_id, "sid": sid_vp_only},
                )
            conn.rollback()

            # 4. Non-destructive downgrade guard refuses when grants or display_title exist
            with pytest.raises(Exception, match="organization_power_grants"):
                downgrade(conn, "f3a9c2e4b718")
            conn.rollback()

            conn.execute(text("DELETE FROM organization_power_grants"))
            conn.commit()
            with pytest.raises(Exception, match="display_title"):
                downgrade(conn, "f3a9c2e4b718")
            conn.rollback()

            # 5. Once clean, downgrade -> re-upgrade succeeds cleanly
            conn.execute(text("UPDATE organization_roles SET display_title = NULL"))
            conn.commit()
            downgrade(conn, "f3a9c2e4b718")
            assert "organization_power_grants" not in set(
                inspect(conn).get_table_names(schema=schema)
            )
            migrate(conn, "head")
            assert "organization_power_grants" in set(
                inspect(conn).get_table_names(schema=schema)
            )
    finally:
        with engine.connect() as cleanup:
            cleanup.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            cleanup.commit()
        engine.dispose()


# =============================================================================
# 2. Central POWER_CATALOG, Implication Closure & Strict Schemas
# =============================================================================


def test_power_catalog_implications_presets_and_strict_schemas():
    assert len(POWER_CATALOG) == 11
    assert len(ALL_OPERATIONAL_POWERS) == 11
    assert ALL_OPERATIONAL_POWERS == tuple(sorted(POWER_CATALOG.keys()))
    assert POWER_PERSONAL_ASSISTANT_USE not in POWER_CATALOG
    assert not is_valid_operational_power(POWER_PERSONAL_ASSISTANT_USE)
    assert is_valid_operational_power(POWER_ATTENDANCE_MANAGE)

    # Transitive closure + defensive ignore of unknown & derived powers
    assert expand_implied_powers([POWER_ATTENDANCE_MANAGE]) == frozenset(
        {POWER_ACTIVITY_READ_INTERNAL, POWER_ATTENDANCE_READ_STATS, POWER_ATTENDANCE_MANAGE}
    )
    assert expand_implied_powers([POWER_REGISTRATION_REVIEW]) == frozenset(
        {POWER_ACTIVITY_READ_INTERNAL, POWER_REGISTRATION_READ, POWER_REGISTRATION_REVIEW}
    )
    assert expand_implied_powers([POWER_PERSONAL_ASSISTANT_USE, "future.unknown"]) == frozenset()
    assert compute_effective_org_powers([]) == ()
    assert compute_effective_org_powers([POWER_PERSONAL_ASSISTANT_USE, "future.unknown"]) == ()
    assert compute_effective_org_powers([POWER_ATTENDANCE_MANAGE]) == (
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ATTENDANCE_MANAGE,
        POWER_ATTENDANCE_READ_STATS,
        POWER_PERSONAL_ASSISTANT_USE,
    )

    # All 4 UX presets exact verification
    assert set(POWER_PRESETS.keys()) == {
        "event_ops",
        "applications_reviewer",
        "activity_drafter",
        "event_manager",
    }
    assert POWER_PRESETS["event_ops"].direct_powers == (
        POWER_ATTENDANCE_MANAGE,
        POWER_REGISTRATION_READ,
        POWER_VOLUNTEER_MANAGE,
    )
    assert POWER_PRESETS["event_ops"].effective_powers == (
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ATTENDANCE_MANAGE,
        POWER_ATTENDANCE_READ_STATS,
        POWER_REGISTRATION_READ,
        POWER_VOLUNTEER_MANAGE,
    )
    assert POWER_PRESETS["applications_reviewer"].direct_powers == (POWER_REGISTRATION_REVIEW,)
    assert POWER_PRESETS["applications_reviewer"].effective_powers == (
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_REGISTRATION_READ,
        POWER_REGISTRATION_REVIEW,
    )
    assert POWER_PRESETS["activity_drafter"].direct_powers == (
        POWER_ACTIVITY_CREATE,
        POWER_ACTIVITY_EDIT,
    )
    assert POWER_PRESETS["activity_drafter"].effective_powers == (
        POWER_ACTIVITY_CREATE,
        POWER_ACTIVITY_EDIT,
        POWER_ACTIVITY_READ_INTERNAL,
    )
    assert POWER_PRESETS["event_manager"].effective_powers == ALL_OPERATIONAL_POWERS

    # Strict extra="forbid" & validation on V3 request schemas
    future_ok = datetime.now(timezone.utc) + timedelta(minutes=10)
    too_soon = datetime.now(timezone.utc) + timedelta(seconds=30)
    naive_dt = datetime(2030, 1, 1, 12, 0, 0)

    req = OrgMemberAddRequest(student_id=10, display_title="  Event Lead  ", preset_id="event_ops")
    assert req.display_title == "Event Lead"
    assert OrgMemberAddRequest(student_id=10, display_title="   ").display_title is None

    for bad_add in (
        {"student_id": 10, "extra_field": 1},
        {"student_id": True},
        {"student_id": 10, "preset_id": "event_ops", "powers": []},
        {"student_id": 10, "preset_id": "unknown_preset"},
        {"student_id": 10, "powers": [POWER_PERSONAL_ASSISTANT_USE]},
        {"student_id": 10, "powers": ["nonexistent.power"]},
        {"student_id": 10, "powers": [POWER_ATTENDANCE_MANAGE, POWER_ATTENDANCE_MANAGE]},
        {"student_id": 10, "expires_at": naive_dt},
        {"student_id": 10, "expires_at": too_soon},
        {"student_id": 10, "display_title": "x" * 65},
    ):
        with pytest.raises(PydanticValidationError):
            OrgMemberAddRequest.model_validate(bad_add)

    assert OrgMemberUpdateRequest(display_title="   ").display_title is None
    with pytest.raises(PydanticValidationError):
        OrgMemberUpdateRequest.model_validate({})
    with pytest.raises(PydanticValidationError):
        OrgMemberUpdateRequest.model_validate({"display_title": "Ok", "extra": 1})

    OrgMemberPowersReplaceRequest.model_validate({"powers": []})
    OrgMemberPowersReplaceRequest.model_validate(
        {"preset_id": "event_ops", "preset_expires_at": future_ok}
    )
    for bad_replace in (
        {},
        {"preset_id": None, "powers": None},
        {"preset_id": "event_ops", "powers": []},
        {"powers": [], "preset_expires_at": future_ok},
        {"powers": [{"power": POWER_PERSONAL_ASSISTANT_USE}]},
        {"powers": [{"power": POWER_ATTENDANCE_MANAGE}, {"power": POWER_ATTENDANCE_MANAGE}]},
        {"powers": [{"power": POWER_ATTENDANCE_MANAGE, "expires_at": naive_dt}]},
        {"powers": [{"power": POWER_ATTENDANCE_MANAGE, "expires_at": too_soon}]},
        {"powers": [], "rogue": True},
    ):
        with pytest.raises(PydanticValidationError):
            OrgMemberPowersReplaceRequest.model_validate(bad_replace)


# =============================================================================
# 3. Refactored PermissionService (C6 v3) Matrix & Instant Expiry
# =============================================================================


async def test_permission_service_v3_member_grants_expiry_and_governance(db_session: AsyncSession):
    owner_admin, _ = await _mk_user(db_session, name="Owner Admin", user_type=UserType.ADMIN)
    other_admin, _ = await _mk_user(db_session, name="Other Admin", user_type=UserType.ADMIN)
    org_a = Organization(name="CESS V3", created_by=owner_admin.id, is_active=True)
    org_b = Organization(name="Robotics V3", created_by=other_admin.id, is_active=True)
    org_inactive = Organization(name="Closed Club", created_by=owner_admin.id, is_active=False)
    db_session.add_all([org_a, org_b, org_inactive])
    await db_session.flush()
    assert org_a.id and org_b.id and org_inactive.id

    real_pres, real_pres_stu = await _mk_user(db_session, name="Real Pres")
    acting_pres, acting_stu = await _mk_user(db_session, name="Acting Pres")
    mem_zero, mem_zero_stu = await _mk_user(db_session, name="Zero Member")
    mem_ops, mem_ops_stu = await _mk_user(db_session, name="Ops Member")
    mem_exp, mem_exp_stu = await _mk_user(db_session, name="Expired Member")
    mem_unknown, mem_unknown_stu = await _mk_user(db_session, name="Unknown Power Member")
    assert real_pres_stu and acting_stu and mem_zero_stu and mem_ops_stu and mem_exp_stu and mem_unknown_stu

    now = datetime.now(timezone.utc)
    db_session.add_all(
        [
            OrganizationRole(
                student_id=real_pres_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            # Real president also given an acting row -> real takes precedence!
            OrganizationRole(
                student_id=real_pres_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_acting=True,
                is_active=True,
            ),
            # Acting president is also a MEMBER in org_a
            OrganizationRole(
                student_id=acting_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                display_title="Logistics Lead",
                is_active=True,
            ),
            OrganizationRole(
                student_id=acting_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_acting=True,
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_zero_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                display_title="General Member",
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_ops_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                display_title="Event Ops Lead",
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_exp_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_unknown_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                is_active=True,
            ),
        ]
    )
    db_session.add_all(
        [
            OrganizationPowerGrant(
                org_id=org_a.id,
                student_id=mem_ops_stu.id,
                power=POWER_ATTENDANCE_MANAGE,
                granted_by=real_pres.id,
                granted_at=now,
                expires_at=now + timedelta(hours=2),
            ),
            # Already expired grant (unrevoked) -> MUST be ignored immediately!
            OrganizationPowerGrant(
                org_id=org_a.id,
                student_id=mem_exp_stu.id,
                power=POWER_ATTENDANCE_MANAGE,
                granted_by=real_pres.id,
                granted_at=now - timedelta(hours=2),
                expires_at=now - timedelta(seconds=1),
            ),
            # Unknown / derived power stored directly in DB -> defensively ignored!
            OrganizationPowerGrant(
                org_id=org_a.id,
                student_id=mem_unknown_stu.id,
                power="future.unknown_power",
                granted_by=real_pres.id,
                granted_at=now,
            ),
            OrganizationPowerGrant(
                org_id=org_a.id,
                student_id=mem_unknown_stu.id,
                power=POWER_PERSONAL_ASSISTANT_USE,
                granted_by=real_pres.id,
                granted_at=now,
            ),
        ]
    )
    act_a = Activity(
        org_id=org_a.id,
        created_by=real_pres.id,
        title="Org A Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
    )
    act_b = Activity(
        org_id=org_b.id,
        created_by=other_admin.id,
        title="Org B Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
    )
    db_session.add_all([act_a, act_b])
    await db_session.flush()

    # 1. Zero-power member, expired-grant member, unknown-power member -> zero powers & no personal_assistant.use
    for no_power_user in (mem_zero, mem_exp, mem_unknown):
        assert not await PermissionService.can(db_session, no_power_user, POWER_PERSONAL_ASSISTANT_USE)
        assert not await PermissionService.can(
            db_session, no_power_user, POWER_PERSONAL_ASSISTANT_USE, org_id=org_a.id
        )
        assert not await PermissionService.can(
            db_session, no_power_user, POWER_ATTENDANCE_MANAGE, org_id=org_a.id
        )
        assert await PermissionService.list_authorized_organizations(db_session, no_power_user) == []

    # 2. Powered member (`attendance.manage`) gets exact sorted implied powers + personal_assistant.use
    expected_ops_powers = (
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ATTENDANCE_MANAGE,
        POWER_ATTENDANCE_READ_STATS,
        POWER_PERSONAL_ASSISTANT_USE,
    )
    assert await PermissionService.can(db_session, mem_ops, POWER_PERSONAL_ASSISTANT_USE)
    assert await PermissionService.can(db_session, mem_ops, POWER_PERSONAL_ASSISTANT_USE, org_id=org_a.id)
    assert not await PermissionService.can(db_session, mem_ops, POWER_PERSONAL_ASSISTANT_USE, org_id=org_b.id)
    assert await PermissionService.can(db_session, mem_ops, POWER_ATTENDANCE_MANAGE, org_id=org_a.id)
    assert await PermissionService.can(db_session, mem_ops, POWER_ATTENDANCE_READ_STATS, resource=act_a)
    assert await PermissionService.can(db_session, mem_ops, POWER_ACTIVITY_READ_INTERNAL, resource=act_a)
    assert not await PermissionService.can(db_session, mem_ops, POWER_ACTIVITY_PUBLISH, org_id=org_a.id)
    # Mismatched org_id and resource -> False
    assert not await PermissionService.can(
        db_session, mem_ops, POWER_ATTENDANCE_MANAGE, org_id=org_b.id, resource=act_a
    )
    assert not await PermissionService.can(
        db_session, mem_ops, POWER_PERSONAL_ASSISTANT_USE, org_id=org_b.id, resource=act_a
    )

    ops_orgs = await PermissionService.list_authorized_organizations(db_session, mem_ops)
    assert len(ops_orgs) == 1
    assert ops_orgs[0].org_id == org_a.id
    assert ops_orgs[0].role == "MEMBER"
    assert ops_orgs[0].is_acting is False
    assert ops_orgs[0].display_title == "Event Ops Lead"
    assert ops_orgs[0].powers == expected_ops_powers
    assert ops_orgs[0].can_manage_members is False

    # 3. Real vs Acting precedence and Admin can_manage_members ownership scoping
    real_orgs = await PermissionService.list_authorized_organizations(db_session, real_pres)
    assert len(real_orgs) == 1
    assert real_orgs[0].role == "PRESIDENT"
    assert real_orgs[0].is_acting is False
    assert real_orgs[0].powers == ALL_FULL_ORG_POWERS
    assert real_orgs[0].can_manage_members is True

    acting_orgs = await PermissionService.list_authorized_organizations(db_session, acting_pres)
    assert len(acting_orgs) == 1
    assert acting_orgs[0].role == "PRESIDENT"
    assert acting_orgs[0].is_acting is True
    assert acting_orgs[0].powers == ALL_FULL_ORG_POWERS
    assert acting_orgs[0].can_manage_members is False

    owner_admin_orgs = {
        o.org_id: o for o in await PermissionService.list_authorized_organizations(db_session, owner_admin)
    }
    assert org_a.id in owner_admin_orgs and owner_admin_orgs[org_a.id].can_manage_members is True
    assert org_b.id in owner_admin_orgs and owner_admin_orgs[org_b.id].can_manage_members is False
    assert org_inactive.id not in owner_admin_orgs

    # 4. Governance helper matrix (`can_view_org_team` vs `can_manage_org_members`)
    assert await PermissionService.can_view_org_team(db_session, real_pres, org_a.id)
    assert await PermissionService.can_manage_org_members(db_session, real_pres, org_a.id)

    assert await PermissionService.can_view_org_team(db_session, acting_pres, org_a.id)
    assert not await PermissionService.can_manage_org_members(db_session, acting_pres, org_a.id)

    assert await PermissionService.can_view_org_team(db_session, owner_admin, org_a.id)
    assert await PermissionService.can_manage_org_members(db_session, owner_admin, org_a.id)
    assert not await PermissionService.can_view_org_team(db_session, other_admin, org_a.id)
    assert not await PermissionService.can_manage_org_members(db_session, other_admin, org_a.id)

    assert not await PermissionService.can_view_org_team(db_session, mem_ops, org_a.id)
    assert not await PermissionService.can_manage_org_members(db_session, mem_ops, org_a.id)
    assert not await PermissionService.can_view_org_team(db_session, owner_admin, org_inactive.id)
    assert not await PermissionService.can_manage_org_members(db_session, owner_admin, org_inactive.id)


# =============================================================================
# 4. HTTP API: Org Members, Power Grants, Audit, Governance & no-store
# =============================================================================


async def test_org_members_power_grants_audit_governance_and_no_store_api(
    client, db_session: AsyncSession
):
    owner_admin, _ = await _mk_user(db_session, name="Org Admin", user_type=UserType.ADMIN)
    other_admin, _ = await _mk_user(db_session, name="Other Admin", user_type=UserType.ADMIN)
    org = Organization(name="CESS API Org", created_by=owner_admin.id, is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_user(db_session, name="Chandra", university_id="STU-2022-0001")
    acting, acting_stu = await _mk_user(db_session, name="Sarah Lin", university_id="STU-2023-0042")
    rahim, rahim_stu = await _mk_user(
        db_session, name="Rahim Ahmed", university_id="STU-2023-0012", department=Department.CST, year=3
    )
    inactive_u, inactive_stu = await _mk_user(
        db_session, name="Inactive Student", university_id="STU-2021-9999", is_active=False
    )
    outsider, outsider_stu = await _mk_user(db_session, name="Outsider", university_id="STU-2024-0009")
    assert pres_stu and acting_stu and rahim_stu and inactive_stu and outsider_stu

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            OrganizationRole(
                student_id=acting_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_acting=True,
                is_active=True,
                assigned_by=pres.id,
            ),
        ]
    )
    await db_session.flush()

    pres_h = _auth_header(pres, pres_stu)
    acting_h = _auth_header(acting, acting_stu)
    owner_admin_h = _auth_header(owner_admin)
    other_admin_h = _auth_header(other_admin)
    rahim_h = _auth_header(rahim, rahim_stu)
    outsider_h = _auth_header(outsider, outsider_stu)

    # 1. GET /api/organizations/power-catalog (any active user, Cache-Control: no-store even on 401)
    r_cat_unauth = await client.get("/api/organizations/power-catalog")
    assert r_cat_unauth.status_code in (401, 403)
    assert r_cat_unauth.headers.get("cache-control") == "no-store"

    r_cat = await client.get("/api/organizations/power-catalog", headers=outsider_h)
    assert r_cat.status_code == 200, r_cat.text
    assert r_cat.headers.get("cache-control") == "no-store"
    cat = r_cat.json()
    assert len(cat["powers"]) == 11
    assert len(cat["presets"]) == 4
    assert all(p["id"] != POWER_PERSONAL_ASSISTANT_USE for p in cat["powers"])
    event_ops = next(p for p in cat["presets"] if p["id"] == "event_ops")
    assert POWER_REGISTRATION_READ in event_ops["direct_powers"]

    # 2. GET /acting-president allows org-owning admin (require_org_team_viewer), denies non-owning admin
    r_ap_admin = await client.get(f"/api/organizations/{org.id}/acting-president", headers=owner_admin_h)
    assert r_ap_admin.status_code == 200, r_ap_admin.text
    assert [a["student_id"] for a in r_ap_admin.json()["acting_presidents"]] == [acting_stu.id]

    r_ap_other_admin = await client.get(f"/api/organizations/{org.id}/acting-president", headers=other_admin_h)
    assert r_ap_other_admin.status_code == 403

    # 3. GET /members & GET /power-audit: real pres, acting pres, org-owning admin allowed; others 403 + no-store
    for hdrs, expected_can_manage in (
        (pres_h, True),
        (owner_admin_h, True),
        (acting_h, False),
    ):
        r_m = await client.get(f"/api/organizations/{org.id}/members", headers=hdrs)
        assert r_m.status_code == 200, r_m.text
        assert r_m.headers.get("cache-control") == "no-store"
        body = r_m.json()
        assert body["org_id"] == org.id
        assert body["can_manage_members"] is expected_can_manage
        assert body["president"]["student_id"] == pres_stu.id
        assert [a["student_id"] for a in body["acting_presidents"]] == [acting_stu.id]

        r_a = await client.get(f"/api/organizations/{org.id}/power-audit", headers=hdrs)
        assert r_a.status_code == 200, r_a.text
        assert r_a.headers.get("cache-control") == "no-store"

    for denied_h in (other_admin_h, outsider_h, rahim_h):
        r_d1 = await client.get(f"/api/organizations/{org.id}/members", headers=denied_h)
        assert r_d1.status_code == 403
        assert r_d1.headers.get("cache-control") == "no-store"
        r_d2 = await client.get(f"/api/organizations/{org.id}/power-audit", headers=denied_h)
        assert r_d2.status_code == 403
        assert r_d2.headers.get("cache-control") == "no-store"

    # Unknown org -> 404 + no-store
    r_404 = await client.get("/api/organizations/999999/members", headers=pres_h)
    assert r_404.status_code == 404
    assert r_404.json()["details"]["code"] == "organization_not_found"
    assert r_404.headers.get("cache-control") == "no-store"

    # 4. Acting President MUST receive 403 + no-store on all member/power mutations
    for method, url, payload in (
        ("post", f"/api/organizations/{org.id}/members", {"student_id": rahim_stu.id}),
        ("patch", f"/api/organizations/{org.id}/members/{rahim_stu.id}", {"display_title": "X"}),
        ("put", f"/api/organizations/{org.id}/members/{rahim_stu.id}/powers", {"powers": []}),
        ("delete", f"/api/organizations/{org.id}/members/{rahim_stu.id}", None),
    ):
        kwargs = {"headers": acting_h}
        if payload is not None:
            kwargs["json"] = payload
        r_act_deny = await getattr(client, method)(url, **kwargs)
        assert r_act_deny.status_code == 403, (method, url, r_act_deny.text)
        assert r_act_deny.headers.get("cache-control") == "no-store"

    # 5. POST /members business error codes + no-store
    r_nf = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": 9999999},
    )
    assert r_nf.status_code == 404
    assert r_nf.json()["details"]["code"] == "student_not_found"
    assert r_nf.headers.get("cache-control") == "no-store"

    r_inact = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": inactive_stu.id},
    )
    assert r_inact.status_code == 400
    assert r_inact.json()["details"]["code"] == "student_inactive"
    assert r_inact.headers.get("cache-control") == "no-store"

    r_pres_err = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": pres_stu.id},
    )
    assert r_pres_err.status_code == 400
    assert r_pres_err.json()["details"]["code"] == "cannot_modify_president"
    assert r_pres_err.headers.get("cache-control") == "no-store"

    # Schema 422 returns Cache-Control: no-store
    r_422 = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": rahim_stu.id, "powers": [POWER_PERSONAL_ASSISTANT_USE]},
    )
    assert r_422.status_code == 422
    assert r_422.headers.get("cache-control") == "no-store"

    # 6. POST /members with preset_id="event_ops" -> 201 Created
    r_add = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={
            "student_id": rahim_stu.id,
            "display_title": "Event Ops Lead",
            "preset_id": "event_ops",
        },
    )
    assert r_add.status_code == 201, r_add.text
    assert r_add.headers.get("cache-control") == "no-store"
    added = r_add.json()
    assert added["student_id"] == rahim_stu.id
    assert added["display_title"] == "Event Ops Lead"
    assert added["is_also_acting_president"] is False
    assert [g["power"] for g in added["direct_powers"]] == [
        POWER_ATTENDANCE_MANAGE,
        POWER_REGISTRATION_READ,
        POWER_VOLUNTEER_MANAGE,
    ]
    assert added["effective_powers"] == [
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ATTENDANCE_MANAGE,
        POWER_ATTENDANCE_READ_STATS,
        POWER_PERSONAL_ASSISTANT_USE,
        POWER_REGISTRATION_READ,
        POWER_VOLUNTEER_MANAGE,
    ]

    # Duplicate add -> 409 already_member
    r_dup = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=owner_admin_h,
        json={"student_id": rahim_stu.id},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["details"]["code"] == "already_member"
    assert r_dup.headers.get("cache-control") == "no-store"

    # 7. PATCH /members/{student_id} updates display_title without modifying grants
    r_patch = await client.patch(
        f"/api/organizations/{org.id}/members/{rahim_stu.id}",
        headers=owner_admin_h,
        json={"display_title": "Operations Coordinator"},
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.headers.get("cache-control") == "no-store"
    assert r_patch.json()["display_title"] == "Operations Coordinator"
    assert len(r_patch.json()["direct_powers"]) == 3

    r_patch_404 = await client.patch(
        f"/api/organizations/{org.id}/members/{outsider_stu.id}",
        headers=pres_h,
        json={"display_title": "Ghost"},
    )
    assert r_patch_404.status_code == 404
    assert r_patch_404.json()["details"]["code"] == "member_not_found"

    # 8. PUT /members/{student_id}/powers: diff semantics (untouched, expiry_updated, replaced, added)
    orig_att_granted_at = next(
        g["granted_at"] for g in added["direct_powers"] if g["power"] == POWER_ATTENDANCE_MANAGE
    )
    exp_vol = (datetime.now(timezone.utc) + timedelta(days=7)).replace(microsecond=0)
    r_put = await client.put(
        f"/api/organizations/{org.id}/members/{rahim_stu.id}/powers",
        headers=pres_h,
        json={
            "powers": [
                {"power": POWER_ATTENDANCE_MANAGE, "expires_at": None},  # unchanged
                {"power": POWER_VOLUNTEER_MANAGE, "expires_at": exp_vol.isoformat()},  # expiry_updated
                {"power": POWER_ACTIVITY_CREATE, "expires_at": None},  # added
                # registration.read omitted -> replaced
            ]
        },
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.headers.get("cache-control") == "no-store"
    put_body = r_put.json()
    put_direct = {g["power"]: g for g in put_body["direct_powers"]}
    assert set(put_direct.keys()) == {
        POWER_ACTIVITY_CREATE,
        POWER_ATTENDANCE_MANAGE,
        POWER_VOLUNTEER_MANAGE,
    }
    assert put_direct[POWER_ATTENDANCE_MANAGE]["granted_at"] == orig_att_granted_at
    assert put_direct[POWER_VOLUNTEER_MANAGE]["expires_at"] is not None

    # Verify audit reasons recorded accurately
    r_audit = await client.get(
        f"/api/organizations/{org.id}/power-audit",
        params={"student_id": rahim_stu.id, "limit": 20},
        headers=acting_h,
    )
    assert r_audit.status_code == 200, r_audit.text
    audit_entries = r_audit.json()["entries"]
    reasons_by_power = {
        (e["power"], e["revoke_reason"]) for e in audit_entries if e["revoke_reason"] is not None
    }
    assert (POWER_REGISTRATION_READ, "replaced") in reasons_by_power
    assert (POWER_VOLUNTEER_MANAGE, "expiry_updated") in reasons_by_power
    assert all(e["student_name"] == "Rahim Ahmed" for e in audit_entries)

    # 9. Re-granting an expired-but-unrevoked power marks expired row ('expired') before insert
    vol_row = (
        await db_session.exec(
            select(OrganizationPowerGrant).where(
                OrganizationPowerGrant.org_id == org.id,
                OrganizationPowerGrant.student_id == rahim_stu.id,
                OrganizationPowerGrant.power == POWER_VOLUNTEER_MANAGE,
                OrganizationPowerGrant.revoked_at.is_(None),
            )
        )
    ).one()
    vol_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.add(vol_row)
    await db_session.flush()

    # Instant query-time enforcement: volunteer.manage is gone BEFORE any write
    assert not await PermissionService.can(db_session, rahim, POWER_VOLUNTEER_MANAGE, org_id=org.id)

    # Re-granting volunteer.manage via PUT /powers MUST NOT hit uq_org_power_grants_active
    r_regrant = await client.put(
        f"/api/organizations/{org.id}/members/{rahim_stu.id}/powers",
        headers=pres_h,
        json={"powers": [{"power": POWER_VOLUNTEER_MANAGE, "expires_at": None}]},
    )
    assert r_regrant.status_code == 200, r_regrant.text
    assert [g["power"] for g in r_regrant.json()["direct_powers"]] == [POWER_VOLUNTEER_MANAGE]
    assert await PermissionService.can(db_session, rahim, POWER_VOLUNTEER_MANAGE, org_id=org.id)

    r_audit_exp = await client.get(
        f"/api/organizations/{org.id}/power-audit",
        params={"student_id": rahim_stu.id},
        headers=pres_h,
    )
    exp_rows = [
        e for e in r_audit_exp.json()["entries"]
        if e["power"] == POWER_VOLUNTEER_MANAGE and e["revoke_reason"] == "expired"
    ]
    assert len(exp_rows) == 1
    assert exp_rows[0]["revoked_by_user_id"] is None

    # 10. DELETE /members/{student_id}: blocks real pres (400) & acting pres (409), revokes normal member atomically
    r_del_pres = await client.delete(
        f"/api/organizations/{org.id}/members/{pres_stu.id}",
        headers=pres_h,
    )
    assert r_del_pres.status_code == 400
    assert r_del_pres.json()["details"]["code"] == "cannot_remove_president"
    assert r_del_pres.headers.get("cache-control") == "no-store"

    # Add acting president also as a member with powers, then attempt DELETE /members -> 409 acting_president_active
    r_add_act_mem = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={
            "student_id": acting_stu.id,
            "display_title": "Deputy Ops",
            "powers": [POWER_ATTENDANCE_MANAGE],
        },
    )
    assert r_add_act_mem.status_code == 201, r_add_act_mem.text
    assert r_add_act_mem.json()["is_also_acting_president"] is True

    r_del_acting = await client.delete(
        f"/api/organizations/{org.id}/members/{acting_stu.id}",
        headers=pres_h,
    )
    assert r_del_acting.status_code == 409
    assert r_del_acting.json()["details"]["code"] == "acting_president_active"
    assert r_del_acting.headers.get("cache-control") == "no-store"

    # Legacy dual-role precedence: lower-id active MEMBER + higher-id active real PRESIDENT
    # MUST return 400 cannot_modify_president on POST and 400 cannot_remove_president on DELETE.
    legacy_dual_pres, legacy_dual_stu = await _mk_user(
        db_session, name="Legacy Dual Pres", university_id="STU-2022-8888"
    )
    assert legacy_dual_stu and legacy_dual_stu.id
    db_session.add(
        OrganizationRole(
            student_id=legacy_dual_stu.id,
            org_id=org.id,
            role=OrgRole.MEMBER,
            is_acting=False,
            is_active=True,
        )
    )
    await db_session.flush()
    db_session.add(
        OrganizationRole(
            student_id=legacy_dual_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_acting=True,
            is_active=True,
        )
    )
    await db_session.flush()
    db_session.add(
        OrganizationRole(
            student_id=legacy_dual_stu.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_acting=False,
            is_active=True,
        )
    )
    await db_session.flush()

    r_dual_add = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": legacy_dual_stu.id},
    )
    assert r_dual_add.status_code == 400, r_dual_add.text
    assert r_dual_add.json()["details"]["code"] == "cannot_modify_president"

    r_dual_del = await client.delete(
        f"/api/organizations/{org.id}/members/{legacy_dual_stu.id}",
        headers=pres_h,
    )
    assert r_dual_del.status_code == 400, r_dual_del.text
    assert r_dual_del.json()["details"]["code"] == "cannot_remove_president"

    # Remove normal member Rahim -> 204 + revokes all active grants with revoke_reason='member_removed'
    r_del = await client.delete(
        f"/api/organizations/{org.id}/members/{rahim_stu.id}",
        headers=pres_h,
    )
    assert r_del.status_code == 204
    assert r_del.headers.get("cache-control") == "no-store"
    assert not await PermissionService.can(db_session, rahim, POWER_PERSONAL_ASSISTANT_USE)
    assert not await PermissionService.can(db_session, rahim, POWER_VOLUNTEER_MANAGE, org_id=org.id)

    # Idempotent repeat DELETE -> 204
    r_del_again = await client.delete(
        f"/api/organizations/{org.id}/members/{rahim_stu.id}",
        headers=pres_h,
    )
    assert r_del_again.status_code == 204

    # Reactivation after removal creates a fresh active MEMBER row (preserving historical deactivated row)
    r_readd = await client.post(
        f"/api/organizations/{org.id}/members",
        headers=pres_h,
        json={"student_id": rahim_stu.id, "display_title": "Returned Member", "powers": []},
    )
    assert r_readd.status_code == 201, r_readd.text
    assert r_readd.json()["direct_powers"] == []
    assert r_readd.json()["effective_powers"] == []
    all_rahim_roles = (
        await db_session.exec(
            select(OrganizationRole).where(
                OrganizationRole.org_id == org.id,
                OrganizationRole.student_id == rahim_stu.id,
                OrganizationRole.role == OrgRole.MEMBER,
            )
        )
    ).all()
    assert len(all_rahim_roles) == 2
    assert sum(1 for r in all_rahim_roles if r.is_active) == 1


# =============================================================================
# 5. Additive /api/auth/me, /personal-dm, pa-<uid> Credential & /ai-tools/v2
# =============================================================================


async def test_auth_me_filters_inactive_orgs_dedupes_dual_role_and_exposes_powers(
    client, db_session: AsyncSession
):
    active_org = Organization(name="Active Club", is_active=True)
    inactive_org = Organization(name="Archived Club", is_active=False)
    db_session.add_all([active_org, inactive_org])
    await db_session.flush()
    assert active_org.id and inactive_org.id

    pres, pres_stu = await _mk_user(db_session, name="Real Pres")
    dual, dual_stu = await _mk_user(db_session, name="Dual Acting Member")
    mem_zero, mem_zero_stu = await _mk_user(db_session, name="Zero Member")
    mem_pow, mem_pow_stu = await _mk_user(db_session, name="Powered Member")
    assert pres_stu and dual_stu and mem_zero_stu and mem_pow_stu

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=active_org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            # Inactive org role MUST be filtered out!
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=inactive_org.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
                is_active=True,
            ),
            # Dual MEMBER + Acting President in same active org -> deduped to 1 PRESIDENT (is_acting=True)
            OrganizationRole(
                student_id=dual_stu.id,
                org_id=active_org.id,
                role=OrgRole.MEMBER,
                display_title="Event Ops Lead",
                is_active=True,
            ),
            OrganizationRole(
                student_id=dual_stu.id,
                org_id=active_org.id,
                role=OrgRole.PRESIDENT,
                is_acting=True,
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_zero_stu.id,
                org_id=active_org.id,
                role=OrgRole.MEMBER,
                display_title="Club Member",
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_pow_stu.id,
                org_id=active_org.id,
                role=OrgRole.MEMBER,
                display_title="Attendance Lead",
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_pow_stu.id,
                org_id=inactive_org.id,
                role=OrgRole.MEMBER,
                is_active=True,
            ),
            OrganizationPowerGrant(
                org_id=active_org.id,
                student_id=mem_pow_stu.id,
                power=POWER_ATTENDANCE_MANAGE,
            ),
            OrganizationPowerGrant(
                org_id=active_org.id,
                student_id=dual_stu.id,
                power=POWER_REGISTRATION_REVIEW,
            ),
        ]
    )
    await db_session.flush()

    # Real president: only active_org, 11 sorted powers, can_manage_members=True
    r_pres = await client.get("/api/auth/me", headers=_auth_header(pres, pres_stu))
    assert r_pres.status_code == 200
    roles_pres = r_pres.json()["organization_roles"]
    assert len(roles_pres) == 1
    assert roles_pres[0]["org_id"] == active_org.id
    assert roles_pres[0]["role"] == "PRESIDENT"
    assert roles_pres[0]["is_acting"] is False
    assert roles_pres[0]["can_manage_members"] is True
    assert roles_pres[0]["powers"] == list(ALL_FULL_ORG_POWERS)

    # Dual MEMBER + Acting President: deduped to 1 entry with PRESIDENT, is_acting=True, can_manage_members=False
    r_dual = await client.get("/api/auth/me", headers=_auth_header(dual, dual_stu))
    assert r_dual.status_code == 200
    roles_dual = r_dual.json()["organization_roles"]
    assert len(roles_dual) == 1
    assert roles_dual[0]["role"] == "PRESIDENT"
    assert roles_dual[0]["is_acting"] is True
    assert roles_dual[0]["can_manage_members"] is False
    assert roles_dual[0]["powers"] == list(ALL_FULL_ORG_POWERS)

    # Revoking Acting President falls back cleanly to MEMBER with remaining valid grants!
    r_rev = await client.delete(
        f"/api/organizations/{active_org.id}/acting-president/{dual_stu.id}",
        headers=_auth_header(pres, pres_stu),
    )
    assert r_rev.status_code == 200
    r_dual_after = await client.get("/api/auth/me", headers=_auth_header(dual, dual_stu))
    roles_dual_after = r_dual_after.json()["organization_roles"]
    assert len(roles_dual_after) == 1
    assert roles_dual_after[0]["role"] == "MEMBER"
    assert roles_dual_after[0]["is_acting"] is False
    assert roles_dual_after[0]["display_title"] == "Event Ops Lead"
    assert roles_dual_after[0]["can_manage_members"] is False
    assert roles_dual_after[0]["powers"] == [
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_PERSONAL_ASSISTANT_USE,
        POWER_REGISTRATION_READ,
        POWER_REGISTRATION_REVIEW,
    ]

    # Zero-power member
    r_zero = await client.get("/api/auth/me", headers=_auth_header(mem_zero, mem_zero_stu))
    roles_zero = r_zero.json()["organization_roles"]
    assert len(roles_zero) == 1
    assert roles_zero[0]["role"] == "MEMBER"
    assert roles_zero[0]["display_title"] == "Club Member"
    assert roles_zero[0]["powers"] == []
    assert roles_zero[0]["can_manage_members"] is False

    # Powered member (inactive org excluded!)
    r_pow = await client.get("/api/auth/me", headers=_auth_header(mem_pow, mem_pow_stu))
    roles_pow = r_pow.json()["organization_roles"]
    assert len(roles_pow) == 1
    assert roles_pow[0]["org_id"] == active_org.id
    assert roles_pow[0]["display_title"] == "Attendance Lead"
    assert roles_pow[0]["powers"] == [
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ATTENDANCE_MANAGE,
        POWER_ATTENDANCE_READ_STATS,
        POWER_PERSONAL_ASSISTANT_USE,
    ]


async def test_powered_member_personal_dm_credential_revocation_and_ai_tools_v2(
    client, db_session: AsyncSession, v2_env, ai_tools_env  # noqa: F811
):
    _, ai_priv, _ = ai_tools_env
    org = Organization(name="CESS Scoped", is_active=True)
    db_session.add(org)
    await db_session.flush()
    assert org.id

    pres, pres_stu = await _mk_user(db_session, name="Pres")
    drafter, drafter_stu = await _mk_user(db_session, name="Drafter Member")
    vol_mgr, vol_mgr_stu = await _mk_user(db_session, name="Volunteer Manager")
    att_viewer, att_viewer_stu = await _mk_user(db_session, name="Attendance Stats Viewer")
    att_mgr, att_mgr_stu = await _mk_user(db_session, name="Attendance Manager Only")
    zero_mem, zero_stu = await _mk_user(db_session, name="Plain Member")
    assert (
        pres_stu
        and drafter_stu
        and vol_mgr_stu
        and att_viewer_stu
        and att_mgr_stu
        and zero_stu
    )

    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=drafter_stu.id,
                org_id=org.id,
                role=OrgRole.MEMBER,
                display_title="Activity Drafter",
                is_active=True,
            ),
            OrganizationRole(
                student_id=vol_mgr_stu.id,
                org_id=org.id,
                role=OrgRole.MEMBER,
                display_title="Volunteer Coordinator",
                is_active=True,
            ),
            OrganizationRole(
                student_id=att_viewer_stu.id,
                org_id=org.id,
                role=OrgRole.MEMBER,
                display_title="Stats Viewer",
                is_active=True,
            ),
            OrganizationRole(
                student_id=att_mgr_stu.id,
                org_id=org.id,
                role=OrgRole.MEMBER,
                display_title="Window Manager",
                is_active=True,
            ),
            OrganizationRole(
                student_id=zero_stu.id,
                org_id=org.id,
                role=OrgRole.MEMBER,
                is_active=True,
            ),
            OrganizationPowerGrant(
                org_id=org.id,
                student_id=drafter_stu.id,
                power=POWER_ACTIVITY_CREATE,
                granted_by=pres.id,
            ),
            OrganizationPowerGrant(
                org_id=org.id,
                student_id=vol_mgr_stu.id,
                power=POWER_VOLUNTEER_MANAGE,
                granted_by=pres.id,
            ),
            OrganizationPowerGrant(
                org_id=org.id,
                student_id=att_viewer_stu.id,
                power=POWER_ATTENDANCE_READ_STATS,
                granted_by=pres.id,
            ),
            OrganizationPowerGrant(
                org_id=org.id,
                student_id=att_mgr_stu.id,
                power=POWER_ATTENDANCE_MANAGE,
                granted_by=pres.id,
            ),
        ]
    )
    scoped_act = Activity(
        org_id=org.id,
        created_by=pres.id,
        title="Scoped Attendance Event",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.PUBLISHED,
    )
    db_session.add(scoped_act)
    await db_session.flush()
    assert scoped_act.id

    # 1. Zero-power member gets eligible=False on POST /personal-dm
    r_dm_zero = await client.post(
        "/api/messaging/assistant/personal-dm",
        headers=_auth_header(zero_mem, zero_stu),
    )
    assert r_dm_zero.status_code == 200
    assert r_dm_zero.json()["eligible"] is False

    # 2. Powered member gets eligible=True with role="MEMBER", display_title, and sorted powers
    r_dm_drafter = await client.post(
        "/api/messaging/assistant/personal-dm",
        headers=_auth_header(drafter, drafter_stu),
    )
    assert r_dm_drafter.status_code == 200, r_dm_drafter.text
    dm_body = r_dm_drafter.json()
    assert dm_body["eligible"] is True
    assert dm_body["organizations"] == [
        {
            "org_id": org.id,
            "name": "CESS Scoped",
            "role": "MEMBER",
            "is_acting": False,
            "display_title": "Activity Drafter",
            "powers": [
                POWER_ACTIVITY_CREATE,
                POWER_ACTIVITY_READ_INTERNAL,
                POWER_PERSONAL_ASSISTANT_USE,
            ],
            "can_manage_members": False,
            "can_manage_acting_presidents": False,
        }
    ]

    # 3. pa-<user_id> credential minting succeeds while grant active, returns 403 the instant revoked
    cred_tok = _mint_ai_jwt(ai_priv, scope="agents:credential")
    pa_sub = f"pa-{drafter.id}"
    r_cred_ok = await client.post(
        f"/ai-tools/v1/agents/{pa_sub}/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_cred_ok.status_code == 200, r_cred_ok.text

    # 4. GET /ai-tools/v2/users/{id}/context emits MEMBER orgs + display_title (V3-M1b widened DTO)
    ctx_tok = _mint_ai_jwt(ai_priv, scope="users:context")
    r_ctx_mem = await client.get(
        f"/ai-tools/v2/users/{drafter.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": drafter.id},
    )
    assert r_ctx_mem.status_code == 200, r_ctx_mem.text
    assert r_ctx_mem.json()["eligible"] is True
    assert r_ctx_mem.json()["organizations"] == [
        {
            "org_id": org.id,
            "name": "CESS Scoped",
            "role": "MEMBER",
            "is_acting": False,
            "display_title": "Activity Drafter",
            "powers": [
                POWER_ACTIVITY_CREATE,
                POWER_ACTIVITY_READ_INTERNAL,
                POWER_PERSONAL_ASSISTANT_USE,
            ],
            "can_manage_members": False,
            "can_manage_acting_presidents": False,
        }
    ]

    r_ctx_pres = await client.get(
        f"/ai-tools/v2/users/{pres.id}/context",
        headers={"Authorization": f"Bearer {ctx_tok}", "X-Campusly-Actor-Id": pres.id},
    )
    assert r_ctx_pres.status_code == 200, r_ctx_pres.text
    pres_org_ctx = r_ctx_pres.json()["organizations"][0]
    assert pres_org_ctx["display_title"] is None
    assert pres_org_ctx["role"] == "PRESIDENT"
    assert pres_org_ctx["powers"] == list(ALL_FULL_ORG_POWERS)

    # 5. GET /ai-tools/v2/students/search requires volunteer.manage or registration.review
    stu_tok = _mint_ai_jwt(ai_priv, scope="students:search")
    r_search_denied = await client.get(
        "/ai-tools/v2/students/search",
        params={"q": "Member"},
        headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": drafter.id},
    )
    assert r_search_denied.status_code == 403
    assert r_search_denied.json()["error"] == "permission_denied"

    r_search_ok = await client.get(
        "/ai-tools/v2/students/search",
        params={"q": "Member"},
        headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": vol_mgr.id},
    )
    assert r_search_ok.status_code == 200, r_search_ok.text

    # 5b. Attendance reports require ONLY attendance.read_stats (direct or implied by attendance.manage),
    #     NOT volunteer.manage or registration.review!
    att_tok = _mint_ai_jwt(ai_priv, scope="attendance:read")
    for att_user in (att_viewer, att_mgr):
        r_att_act = await client.get(
            f"/ai-tools/v2/activities/{scoped_act.id}/attendance-report",
            headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": att_user.id},
        )
        assert r_att_act.status_code == 200, r_att_act.text
        assert r_att_act.json()["activity_id"] == scoped_act.id

        r_att_org = await client.get(
            f"/ai-tools/v2/orgs/{org.id}/attendance-report",
            params={"activity_ids": str(scoped_act.id)},
            headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": att_user.id},
        )
        assert r_att_org.status_code == 200, r_att_org.text
        assert [r["activity_id"] for r in r_att_org.json()["reports"]] == [scoped_act.id]

        # Still denied student directory search without volunteer.manage / registration.review
        r_att_search = await client.get(
            "/ai-tools/v2/students/search",
            params={"q": "Member"},
            headers={"Authorization": f"Bearer {stu_tok}", "X-Campusly-Actor-Id": att_user.id},
        )
        assert r_att_search.status_code == 403
        assert r_att_search.json()["error"] == "permission_denied"

    # Activity drafter without attendance.read_stats is denied attendance reports (403)
    r_att_drafter = await client.get(
        f"/ai-tools/v2/activities/{scoped_act.id}/attendance-report",
        headers={"Authorization": f"Bearer {att_tok}", "X-Campusly-Actor-Id": drafter.id},
    )
    assert r_att_drafter.status_code == 403
    assert r_att_drafter.json()["error"] == "permission_denied"

    # 6. execute_approved_proposal pre-check uses public PermissionService.can(..., org_id=org_id):
    #    Drafter (activity.create, no activity.publish) can execute draft, gets 403 on publish!
    from app.core import database as core_database

    p_draft = uuid.uuid4()
    actions_draft = [
        {
            "type": "create_activity_bundle",
            "title": "Drafter Scoped Draft",
            "activity_type": "WORKSHOP",
            "create_group": False,
            "sessions": [],
        }
    ]
    chash_draft = compute_proposal_content_hash(
        proposal_id=p_draft, revision=1, org_id=org.id, variant="draft", actions=actions_draft
    )
    outcome = await execute_approved_proposal(
        session_maker=core_database.async_session_maker,
        caller=drafter,
        proposal_id=p_draft,
        revision=1,
        org_id=org.id,
        variant="draft",
        expected_content_hash=chash_draft,
        raw_actions=actions_draft,
    )
    assert outcome.execution_result.activity_status == "DRAFT"

    p_pub = uuid.uuid4()
    chash_pub = compute_proposal_content_hash(
        proposal_id=p_pub, revision=1, org_id=org.id, variant="publish", actions=actions_draft
    )
    with pytest.raises(ProposalExecutionError) as exc_info:
        await execute_approved_proposal(
            session_maker=core_database.async_session_maker,
            caller=drafter,
            proposal_id=p_pub,
            revision=1,
            org_id=org.id,
            variant="publish",
            expected_content_hash=chash_pub,
            raw_actions=actions_draft,
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "permission_denied"

    # 7. Clear drafter's last grant -> pa-<user_id> credential minting IMMEDIATELY returns 403
    r_clear = await client.put(
        f"/api/organizations/{org.id}/members/{drafter_stu.id}/powers",
        headers=_auth_header(pres, pres_stu),
        json={"powers": []},
    )
    assert r_clear.status_code == 200
    assert r_clear.json()["effective_powers"] == []

    r_cred_revoked = await client.post(
        f"/ai-tools/v1/agents/{pa_sub}/credential",
        headers={"Authorization": f"Bearer {cred_tok}"},
    )
    assert r_cred_revoked.status_code == 403
    assert r_cred_revoked.json()["error"] == "permission_denied"


# =============================================================================
# 6. Real-PostgreSQL NullPool Barrier Concurrency Tests
# =============================================================================


async def test_nullpool_barrier_concurrency_members_powers_delete_and_acting_president(
    postgres_url,
):
    """Real PostgreSQL NullPool barrier concurrency tests across POST /members, PUT /powers, DELETE /members, and PUT /acting-president."""
    schema = f"v3_race_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(
        postgres_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_session():
        async with maker() as s:
            yield s

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_session] = _override_get_session

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with engine.connect() as conn:
            await conn.run_sync(migrate)

        # Seed org, real president, and 4 target students
        async with maker() as s:
            org = Organization(name="Concurrency Org", is_active=True)
            s.add(org)
            await s.flush()
            assert org.id
            org_id = int(org.id)

            pres, pres_stu = await _mk_user(s, name="Race Pres")
            _, stu_add = await _mk_user(s, name="Add Target")
            _, stu_pow = await _mk_user(s, name="Powers Target")
            _, stu_del = await _mk_user(s, name="Delete Race Target")
            _, stu_act = await _mk_user(s, name="Acting Double Target")
            _, stu_act_del = await _mk_user(s, name="Acting vs Delete Target")
            assert (
                pres_stu
                and stu_add
                and stu_pow
                and stu_del
                and stu_act
                and stu_act_del
            )

            s.add_all(
                [
                    OrganizationRole(
                        student_id=pres_stu.id,
                        org_id=org_id,
                        role=OrgRole.PRESIDENT,
                        is_acting=False,
                        is_active=True,
                    ),
                    OrganizationRole(
                        student_id=stu_pow.id,
                        org_id=org_id,
                        role=OrgRole.MEMBER,
                        is_active=True,
                    ),
                    # Pre-seed an expired grant on stu_pow so concurrent PUT /powers must both handle expiry safely
                    OrganizationPowerGrant(
                        org_id=org_id,
                        student_id=stu_pow.id,
                        power=POWER_ATTENDANCE_MANAGE,
                        granted_by=pres.id,
                        granted_at=datetime.now(timezone.utc) - timedelta(hours=2),
                        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                    ),
                    OrganizationRole(
                        student_id=stu_del.id,
                        org_id=org_id,
                        role=OrgRole.MEMBER,
                        is_active=True,
                    ),
                    OrganizationPowerGrant(
                        org_id=org_id,
                        student_id=stu_del.id,
                        power=POWER_ACTIVITY_READ_INTERNAL,
                        granted_by=pres.id,
                    ),
                    OrganizationRole(
                        student_id=stu_act_del.id,
                        org_id=org_id,
                        role=OrgRole.MEMBER,
                        is_active=True,
                    ),
                    OrganizationPowerGrant(
                        org_id=org_id,
                        student_id=stu_act_del.id,
                        power=POWER_VOLUNTEER_MANAGE,
                        granted_by=pres.id,
                    ),
                ]
            )
            await s.commit()
            pres_headers = _auth_header(pres, pres_stu)
            stu_add_id = int(stu_add.id)
            stu_pow_id = int(stu_pow.id)
            stu_del_id = int(stu_del.id)
            stu_act_id = int(stu_act.id)
            stu_act_del_id = int(stu_act_del.id)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # --- Case 1: Concurrent POST /members for same (org_id, student_id) ---
            b1 = asyncio.Barrier(2)

            async def _add_member(title: str):
                await asyncio.wait_for(b1.wait(), timeout=WAIT_TIMEOUT)
                return await ac.post(
                    f"/api/organizations/{org_id}/members",
                    headers=pres_headers,
                    json={
                        "student_id": stu_add_id,
                        "display_title": title,
                        "powers": [POWER_ATTENDANCE_MANAGE],
                    },
                )

            r_add_1, r_add_2 = await asyncio.gather(_add_member("Lead A"), _add_member("Lead B"))
            assert sorted([r_add_1.status_code, r_add_2.status_code]) == [201, 409]
            conflict_resp = r_add_1 if r_add_1.status_code == 409 else r_add_2
            assert conflict_resp.json()["details"]["code"] == "already_member"

            async with maker() as s:
                active_roles = (
                    await s.exec(
                        select(OrganizationRole).where(
                            OrganizationRole.org_id == org_id,
                            OrganizationRole.student_id == stu_add_id,
                            OrganizationRole.role == OrgRole.MEMBER,
                            OrganizationRole.is_active == True,  # noqa: E712
                        )
                    )
                ).all()
                assert len(active_roles) == 1

            # --- Case 2: Concurrent PUT /members/{sid}/powers (overlapping sets + expired grant cleanup) ---
            b2 = asyncio.Barrier(2)
            set_a = [POWER_ATTENDANCE_MANAGE, POWER_VOLUNTEER_MANAGE]
            set_b = [POWER_ATTENDANCE_MANAGE, POWER_REGISTRATION_REVIEW]

            async def _replace_powers(powers: list[str]):
                await asyncio.wait_for(b2.wait(), timeout=WAIT_TIMEOUT)
                return await ac.put(
                    f"/api/organizations/{org_id}/members/{stu_pow_id}/powers",
                    headers=pres_headers,
                    json={"powers": [{"power": p, "expires_at": None} for p in powers]},
                )

            r_p1, r_p2 = await asyncio.gather(_replace_powers(set_a), _replace_powers(set_b))
            assert r_p1.status_code == 200, r_p1.text
            assert r_p2.status_code == 200, r_p2.text

            async with maker() as s:
                final_active = sorted(
                    (
                        await s.exec(
                            select(OrganizationPowerGrant.power).where(
                                OrganizationPowerGrant.org_id == org_id,
                                OrganizationPowerGrant.student_id == stu_pow_id,
                                OrganizationPowerGrant.revoked_at.is_(None),
                            )
                        )
                    ).all()
                )
                # Final state MUST equal one of the two complete sets (never a torn half-union!)
                assert final_active in (sorted(set_a), sorted(set_b))

            # --- Case 3: Concurrent PUT /powers vs DELETE /members (ZERO orphan grants!) ---
            b3 = asyncio.Barrier(2)

            async def _put_vs_del():
                await asyncio.wait_for(b3.wait(), timeout=WAIT_TIMEOUT)
                return await ac.put(
                    f"/api/organizations/{org_id}/members/{stu_del_id}/powers",
                    headers=pres_headers,
                    json={"powers": [{"power": POWER_ACTIVITY_PUBLISH, "expires_at": None}]},
                )

            async def _del_vs_put():
                await asyncio.wait_for(b3.wait(), timeout=WAIT_TIMEOUT)
                return await ac.delete(
                    f"/api/organizations/{org_id}/members/{stu_del_id}",
                    headers=pres_headers,
                )

            r_put_race, r_del_race = await asyncio.gather(_put_vs_del(), _del_vs_put())
            assert r_del_race.status_code == 204
            assert r_put_race.status_code in (200, 404)

            async with maker() as s:
                orphan_grants = (
                    await s.exec(
                        select(OrganizationPowerGrant).where(
                            OrganizationPowerGrant.org_id == org_id,
                            OrganizationPowerGrant.student_id == stu_del_id,
                            OrganizationPowerGrant.revoked_at.is_(None),
                        )
                    )
                ).all()
                assert orphan_grants == []

            # Re-adding removed member with powers=[] MUST yield 0 powers (zero reactivatable orphans!)
            r_readd_del = await ac.post(
                f"/api/organizations/{org_id}/members",
                headers=pres_headers,
                json={"student_id": stu_del_id, "powers": []},
            )
            assert r_readd_del.status_code == 201, r_readd_del.text
            assert r_readd_del.json()["direct_powers"] == []
            assert r_readd_del.json()["effective_powers"] == []

            # --- Case 4: Concurrent PUT /acting-president double-assign (idempotent 200, no IntegrityError) ---
            b4 = asyncio.Barrier(2)

            async def _assign_acting():
                await asyncio.wait_for(b4.wait(), timeout=WAIT_TIMEOUT)
                return await ac.put(
                    f"/api/organizations/{org_id}/acting-president",
                    headers=pres_headers,
                    json={"student_id": stu_act_id},
                )

            r_act1, r_act2 = await asyncio.gather(_assign_acting(), _assign_acting())
            assert r_act1.status_code == 200, r_act1.text
            assert r_act2.status_code == 200, r_act2.text

            async with maker() as s:
                acting_rows = (
                    await s.exec(
                        select(OrganizationRole).where(
                            OrganizationRole.org_id == org_id,
                            OrganizationRole.student_id == stu_act_id,
                            OrganizationRole.role == OrgRole.PRESIDENT,
                            OrganizationRole.is_acting == True,  # noqa: E712
                            OrganizationRole.is_active == True,  # noqa: E712
                        )
                    )
                ).all()
                assert len(acting_rows) == 1

            # --- Case 5: Concurrent PUT /acting-president vs DELETE /members ---
            b5 = asyncio.Barrier(2)

            async def _promote_acting():
                await asyncio.wait_for(b5.wait(), timeout=WAIT_TIMEOUT)
                return await ac.put(
                    f"/api/organizations/{org_id}/acting-president",
                    headers=pres_headers,
                    json={"student_id": stu_act_del_id},
                )

            async def _remove_member():
                await asyncio.wait_for(b5.wait(), timeout=WAIT_TIMEOUT)
                return await ac.delete(
                    f"/api/organizations/{org_id}/members/{stu_act_del_id}",
                    headers=pres_headers,
                )

            r_prom, r_rem = await asyncio.gather(_promote_acting(), _remove_member())
            assert r_prom.status_code == 200, r_prom.text
            assert r_rem.status_code in (204, 409)
            async with maker() as s:
                member_active = (
                    await s.exec(
                        select(OrganizationRole).where(
                            OrganizationRole.org_id == org_id,
                            OrganizationRole.student_id == stu_act_del_id,
                            OrganizationRole.role == OrgRole.MEMBER,
                            OrganizationRole.is_active == True,  # noqa: E712
                        )
                    )
                ).all()
                grants_active = (
                    await s.exec(
                        select(OrganizationPowerGrant).where(
                            OrganizationPowerGrant.org_id == org_id,
                            OrganizationPowerGrant.student_id == stu_act_del_id,
                            OrganizationPowerGrant.revoked_at.is_(None),
                        )
                    )
                ).all()
                if r_rem.status_code == 409:
                    assert r_rem.json()["details"]["code"] == "acting_president_active"
                    assert len(member_active) == 1
                    assert len(grants_active) == 1
                else:
                    assert len(member_active) == 0
                    assert len(grants_active) == 0
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()
        await admin_engine.dispose()
