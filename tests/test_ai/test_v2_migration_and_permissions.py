"""Real-PostgreSQL tests for V2 migration (`f3a9c2e4b718`) and C6 `PermissionService`."""
from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect, text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password
from app.models.activity import Activity
from app.models.enums import ActivityStatus, ActivityType, Department, OrgRole, UserType
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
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
from tests.migrations import downgrade, migrate


def test_v2_migration_fresh_upgrade_and_non_destructive_downgrade_guard(postgres_url):
    """Verify fresh upgrade, upgrade from d4f8a1c3e209 -> f3a9c2e4b718, and downgrade guard."""
    schema = f"v2_mig_{uuid.uuid4().hex}"
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    try:
        with engine.connect() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            conn.execute(text(f'SET search_path TO "{schema}"'))
            conn.commit()

            # 1. Upgrade to M3a/M4a head first, then incrementally to V2-M1 head
            migrate(conn, "d4f8a1c3e209")
            tables_before = set(inspect(conn).get_table_names(schema=schema))
            assert "ai_personal_dms" not in tables_before
            assert "ai_approval_receipts" not in tables_before

            migrate(conn, "f3a9c2e4b718")
            tables_after = set(inspect(conn).get_table_names(schema=schema))
            assert "ai_personal_dms" in tables_after
            assert "ai_approval_receipts" in tables_after

            # 2. Seed a user & org, insert an ai_personal_dms row -> downgrade MUST fail closed
            uid = str(uuid.uuid4())
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, name, user_type, is_active, email_verified) "
                    "VALUES (:id, :email, 'x', 'Pres User', 'STUDENT', true, true)"
                ),
                {"id": uid, "email": f"{uid[:8]}@nuist.edu.cn"},
            )
            org_id = conn.execute(
                text("INSERT INTO organizations (name, is_active) VALUES ('Test Org', true) RETURNING id")
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO ai_personal_dms (id, user_id, conversation_id, agent_sub, status, agent_joined_seq) "
                    "VALUES (:id, :uid, :cid, :sub, 'active', 0)"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "uid": uid,
                    "cid": str(uuid.uuid4()),
                    "sub": f"pa-{uid}",
                },
            )
            conn.commit()

            with pytest.raises(Exception, match="ai_personal_dms"):
                downgrade(conn, "d4f8a1c3e209")
            conn.rollback()

            # 3. Remove personal DM row, insert ai_approval_receipts row -> downgrade MUST fail closed
            conn.execute(text("DELETE FROM ai_personal_dms"))
            pid = str(uuid.uuid4())
            conn.execute(
                text(
                    "INSERT INTO ai_approval_receipts "
                    "(id, proposal_id, revision, user_id, org_id, decision, variant, content_hash, "
                    "idempotency_key, execution_status) "
                    "VALUES (:id, :pid, 1, :uid, :oid, 'approve', 'publish', :chash, :ikey, 'succeeded')"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "pid": pid,
                    "uid": uid,
                    "oid": org_id,
                    "chash": "a" * 64,
                    "ikey": f"{pid}:1:publish",
                },
            )
            conn.commit()

            with pytest.raises(Exception, match="ai_approval_receipts"):
                downgrade(conn, "d4f8a1c3e209")
            conn.rollback()

            # 4. Enforce DB-level constraints: mismatched agent_sub & decision/variant pair
            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO ai_personal_dms (id, user_id, conversation_id, agent_sub, status, agent_joined_seq) "
                        "VALUES (:id, :uid, :cid, 'pa-someone-else', 'active', 0)"
                    ),
                    {"id": str(uuid.uuid4()), "uid": uid, "cid": str(uuid.uuid4())},
                )
            conn.rollback()

            with pytest.raises(sa.exc.IntegrityError):
                conn.execute(
                    text(
                        "INSERT INTO ai_approval_receipts "
                        "(id, proposal_id, revision, user_id, org_id, decision, variant, content_hash, "
                        "idempotency_key, execution_status) "
                        "VALUES (:id, :pid, 2, :uid, :oid, 'cancel', 'publish', :chash, :ikey, 'cancelled')"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "pid": pid,
                        "uid": uid,
                        "oid": org_id,
                        "chash": "b" * 64,
                        "ikey": f"{pid}:2:cancel",
                    },
                )
            conn.rollback()

            # 5. Once empty, downgrade and re-upgrade succeed cleanly
            conn.execute(text("DELETE FROM ai_approval_receipts"))
            conn.commit()
            downgrade(conn, "d4f8a1c3e209")
            tables_down = set(inspect(conn).get_table_names(schema=schema))
            assert "ai_personal_dms" not in tables_down
            assert "ai_approval_receipts" not in tables_down

            migrate(conn, "head")
            tables_reup = set(inspect(conn).get_table_names(schema=schema))
            assert "ai_personal_dms" in tables_reup
            assert "ai_approval_receipts" in tables_reup
    finally:
        with engine.connect() as cleanup:
            cleanup.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            cleanup.commit()
        engine.dispose()


async def _mk_user(
    session: AsyncSession,
    *,
    name: str,
    user_type: UserType = UserType.STUDENT,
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
            student_id=f"STU-{uid[:8]}",
            department=Department.CST,
            year=3,
        )
        session.add(student)
        await session.flush()
    return user, student


async def test_permission_service_v2_matrix(db_session: AsyncSession):
    org_a = Organization(name="CESS", is_active=True)
    org_b = Organization(name="Robotics", is_active=True)
    org_inactive = Organization(name="Old Club", is_active=False)
    db_session.add_all([org_a, org_b, org_inactive])
    await db_session.flush()
    assert org_a.id and org_b.id and org_inactive.id

    admin, _ = await _mk_user(db_session, name="Platform Admin", user_type=UserType.ADMIN)
    inactive_admin, _ = await _mk_user(
        db_session, name="Inactive Admin", user_type=UserType.ADMIN, is_active=False
    )
    pres, pres_stu = await _mk_user(db_session, name="Real President")
    acting_pres, acting_stu = await _mk_user(db_session, name="Acting President")
    vp, vp_stu = await _mk_user(db_session, name="Vice President")
    member, mem_stu = await _mk_user(db_session, name="Org Member")
    plain_student, _ = await _mk_user(db_session, name="Plain Student")
    revoked_pres, rev_stu = await _mk_user(db_session, name="Revoked President")
    inactive_org_pres, inact_org_stu = await _mk_user(db_session, name="Inactive Org Pres")

    assert pres_stu and acting_stu and vp_stu and mem_stu and rev_stu and inact_org_stu
    db_session.add_all(
        [
            OrganizationRole(
                student_id=pres_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_acting=False,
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
                student_id=vp_stu.id,
                org_id=org_a.id,
                role=OrgRole.VICE_PRESIDENT,
                is_active=True,
            ),
            OrganizationRole(
                student_id=mem_stu.id,
                org_id=org_a.id,
                role=OrgRole.MEMBER,
                is_active=True,
            ),
            OrganizationRole(
                student_id=rev_stu.id,
                org_id=org_a.id,
                role=OrgRole.PRESIDENT,
                is_active=False,
                deactivated_at=datetime.now(timezone.utc),
            ),
            OrganizationRole(
                student_id=inact_org_stu.id,
                org_id=org_inactive.id,
                role=OrgRole.PRESIDENT,
                is_active=True,
            ),
        ]
    )
    act_a = Activity(
        org_id=org_a.id,
        created_by=pres.id,
        title="Workshop A",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
    )
    act_b = Activity(
        org_id=org_b.id,
        created_by=admin.id,
        title="Workshop B",
        type=ActivityType.WORKSHOP,
        status=ActivityStatus.DRAFT,
    )
    db_session.add_all([act_a, act_b])
    await db_session.flush()

    assert len(ALL_OPERATIONAL_POWERS) == 11
    assert len(ALL_FULL_ORG_POWERS) == 12
    org_scoped_powers = (
        POWER_ACTIVITY_READ_INTERNAL,
        POWER_ACTIVITY_CREATE,
        POWER_ACTIVITY_EDIT,
        POWER_ACTIVITY_PUBLISH,
        POWER_ATTENDANCE_READ_STATS,
        POWER_ATTENDANCE_MANAGE,
        POWER_VOLUNTEER_MANAGE,
        POWER_REGISTRATION_READ,
        POWER_REGISTRATION_REVIEW,
        POWER_GROUP_ASSISTANT_MANAGE,
    )

    # Admin holds all powers for all active orgs
    assert await PermissionService.can(db_session, admin, POWER_PERSONAL_ASSISTANT_USE)
    for p in org_scoped_powers:
        assert await PermissionService.can(db_session, admin, p, org_id=org_a.id)
        assert await PermissionService.can(db_session, admin, p, resource=act_b)
        assert not await PermissionService.can(db_session, admin, p, org_id=org_inactive.id)

    # Inactive admin denied everything
    assert not await PermissionService.can(db_session, inactive_admin, POWER_PERSONAL_ASSISTANT_USE)

    # Real and acting presidents hold all 8 powers for org_a, none for org_b
    for allowed_user in (pres, acting_pres):
        assert await PermissionService.can(db_session, allowed_user, POWER_PERSONAL_ASSISTANT_USE)
        for p in org_scoped_powers:
            assert await PermissionService.can(db_session, allowed_user, p, org_id=org_a.id)
            assert await PermissionService.can(db_session, allowed_user, p, resource=act_a)
            assert not await PermissionService.can(db_session, allowed_user, p, org_id=org_b.id)
            assert not await PermissionService.can(db_session, allowed_user, p, resource=act_b)

    # VP, Member, plain student, revoked president, inactive-org president denied all 8 powers
    for denied_user in (vp, member, plain_student, revoked_pres, inactive_org_pres):
        assert not await PermissionService.can(db_session, denied_user, POWER_PERSONAL_ASSISTANT_USE)
        for p in org_scoped_powers:
            assert not await PermissionService.can(db_session, denied_user, p, org_id=org_a.id)

    # Authorized org list check (real vs acting flag preserved)
    pres_orgs = await PermissionService.list_authorized_organizations(db_session, pres)
    assert len(pres_orgs) == 1
    assert pres_orgs[0].org_id == org_a.id and pres_orgs[0].is_acting is False
    acting_orgs = await PermissionService.list_authorized_organizations(db_session, acting_pres)
    assert len(acting_orgs) == 1
    assert acting_orgs[0].org_id == org_a.id and acting_orgs[0].is_acting is True

    # Unknown power fails fast with ValueError
    with pytest.raises(ValueError, match="Unknown permission power"):
        await PermissionService.can(db_session, admin, "activity.destroy_everything")
