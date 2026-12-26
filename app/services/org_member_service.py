"""Business logic for V3 Organization Members, Dynamic Power Grants & Audit API.

Concurrency invariants (`core-org-powers-v3.md` §4):
    - Every member/power write and acting-president mutation acquires a PostgreSQL
      transaction-scoped advisory lock per `(org_id, student_id)`:
      `pg_advisory_xact_lock(hashtextextended('org_member:<org_id>:<student_id>', 0))`
      followed by `SELECT ... FOR UPDATE` on existing `organization_roles` rows.
    - Before computing diffs or inserting grants, expired-but-unrevoked rows
      (`revoked_at IS NULL AND expires_at <= now`) are marked
      `revoked_at = now, revoked_by = NULL, revoke_reason = 'expired'` and flushed
      so `uq_org_power_grants_active` never collides with expired grants.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Literal, Optional, Sequence

import sqlalchemy as sa
from sqlalchemy.orm import noload, selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import OrgRole
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.organization import (
    ActingPresidentDetails,
    MemberPowerGrantItem,
    MemberPowerGrantSpec,
    OrgMemberAddRequest,
    OrgMemberDetailResponse,
    OrgMemberListResponse,
    OrgMemberPowersReplaceRequest,
    OrgMemberUpdateRequest,
    OrgPowerAuditEntry,
    OrgPowerAuditResponse,
    OrgPresidentSummary,
    PowerCatalogItemResponse,
    PowerCatalogResponse,
    PowerPresetResponse,
)
from app.services.permission_service import PermissionService
from app.services.power_catalog import (
    POWER_CATALOG,
    POWER_CATALOG_LIST,
    POWER_PRESETS,
    POWER_PRESETS_LIST,
    compute_effective_org_powers,
)


def _normalize_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _dept_str(val: object) -> str:
    return str(val.value) if hasattr(val, "value") else str(val)


async def acquire_org_member_lock(
    session: AsyncSession,
    org_id: int,
    student_id: int,
) -> None:
    """Acquire a transaction-scoped advisory lock serializing writes for `(org_id, student_id)`."""
    await session.exec(
        sa.text(
            "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:lock_key AS text), 0))"
        ),
        params={"lock_key": f"org_member:{org_id}:{student_id}"},
    )


async def _lock_student_org_roles(
    session: AsyncSession,
    org_id: int,
    student_id: int,
) -> list[OrganizationRole]:
    rows = (
        await session.exec(
            select(OrganizationRole)
            .options(noload(OrganizationRole.assigned_by_user))  # pyright: ignore[reportArgumentType]
            .where(
                OrganizationRole.org_id == org_id,
                OrganizationRole.student_id == student_id,
            )
            .order_by(OrganizationRole.id.asc())
            .with_for_update(of=OrganizationRole)
        )
    ).all()
    return list(rows)


async def _load_unrevoked_grants_for_update(
    session: AsyncSession,
    org_id: int,
    student_id: int,
) -> list[OrganizationPowerGrant]:
    rows = (
        await session.exec(
            select(OrganizationPowerGrant)
            .where(
                OrganizationPowerGrant.org_id == org_id,
                OrganizationPowerGrant.student_id == student_id,
                OrganizationPowerGrant.revoked_at.is_(None),
            )
            .order_by(OrganizationPowerGrant.id.asc())
            .with_for_update(of=OrganizationPowerGrant)
        )
    ).all()
    return list(rows)


async def _mark_expired_grants_revoked(
    session: AsyncSession,
    grants: list[OrganizationPowerGrant],
    now: datetime,
) -> list[OrganizationPowerGrant]:
    """Mark expired-but-unrevoked rows with `revoke_reason='expired'` and return still-active rows."""
    still_active: list[OrganizationPowerGrant] = []
    marked_any = False
    for row in grants:
        exp = _normalize_utc(row.expires_at)
        if exp is not None and exp <= now:
            row.revoked_at = now
            row.revoked_by = None
            row.revoke_reason = "expired"
            session.add(row)
            marked_any = True
        else:
            still_active.append(row)
    if marked_any:
        await session.flush()
    return still_active


async def _build_member_detail(
    session: AsyncSession,
    *,
    org_id: int,
    member_role: OrganizationRole,
    student: Student,
    is_also_acting_president: bool,
    now: Optional[datetime] = None,
) -> OrgMemberDetailResponse:
    now_utc = now or datetime.now(timezone.utc)
    grant_rows = (
        await session.exec(
            select(OrganizationPowerGrant)
            .where(
                OrganizationPowerGrant.org_id == org_id,
                OrganizationPowerGrant.student_id == member_role.student_id,
                OrganizationPowerGrant.revoked_at.is_(None),
                sa.or_(
                    OrganizationPowerGrant.expires_at.is_(None),
                    OrganizationPowerGrant.expires_at > now_utc,
                ),
            )
            .order_by(OrganizationPowerGrant.power.asc(), OrganizationPowerGrant.id.asc())
        )
    ).all()

    valid_grants = [g for g in grant_rows if g.power in POWER_CATALOG]
    direct_items = [
        MemberPowerGrantItem(
            power=g.power,
            granted_at=g.granted_at,
            expires_at=g.expires_at,
        )
        for g in valid_grants
    ]
    effective = list(compute_effective_org_powers([g.power for g in valid_grants]))

    return OrgMemberDetailResponse(
        student_id=member_role.student_id,
        university_id=student.student_id,
        name=student.user.name,
        department=_dept_str(student.department),
        year=student.year,
        display_title=member_role.display_title,
        is_also_acting_president=is_also_acting_president,
        assigned_at=member_role.assigned_at,
        direct_powers=direct_items,
        effective_powers=effective,
    )


def get_power_catalog() -> PowerCatalogResponse:
    """Return the canonical V3 live operational power catalog and UX presets."""
    return PowerCatalogResponse(
        powers=[
            PowerCatalogItemResponse(
                id=p.id,
                category=p.category,
                label=p.label,
                description=p.description,
                implies=list(p.implies),
                risk_level=p.risk_level,
            )
            for p in POWER_CATALOG_LIST
        ],
        presets=[
            PowerPresetResponse(
                id=preset.id,
                label=preset.label,
                description=preset.description,
                direct_powers=list(preset.direct_powers),
                effective_powers=list(preset.effective_powers),
            )
            for preset in POWER_PRESETS_LIST
        ],
    )


async def list_org_members(
    session: AsyncSession,
    org_id: int,
    caller: User,
) -> OrgMemberListResponse:
    """List the organization's real president, acting presidents, and active members with powers."""
    now_utc = datetime.now(timezone.utc)
    can_manage = await PermissionService.can_manage_org_members(session, caller, org_id)

    role_rows = (
        await session.exec(
            select(OrganizationRole)
            .options(
                selectinload(OrganizationRole.student)  # pyright: ignore[reportArgumentType]
                .selectinload(Student.user)  # pyright: ignore[reportArgumentType]
            )
            .where(
                OrganizationRole.org_id == org_id,
                OrganizationRole.is_active == True,  # noqa: E712
                OrganizationRole.role.in_([OrgRole.PRESIDENT, OrgRole.MEMBER]),
            )
        )
    ).all()

    real_pres_rows = [
        r for r in role_rows if r.role == OrgRole.PRESIDENT and not r.is_acting
    ]
    real_pres_rows.sort(
        key=lambda r: (
            r.assigned_at is not None,
            _normalize_utc(r.assigned_at) or datetime.min.replace(tzinfo=timezone.utc),
            r.id or 0,
        ),
        reverse=True,
    )
    president_summary: Optional[OrgPresidentSummary] = None
    if real_pres_rows:
        p = real_pres_rows[0]
        president_summary = OrgPresidentSummary(
            student_id=p.student_id,
            university_id=p.student.student_id,
            name=p.student.user.name,
            display_title=p.display_title,
            assigned_at=p.assigned_at,
        )

    acting_rows = [
        r for r in role_rows if r.role == OrgRole.PRESIDENT and r.is_acting
    ]
    acting_rows.sort(
        key=lambda r: (
            _normalize_utc(r.assigned_at) or datetime.max.replace(tzinfo=timezone.utc),
            r.id or 0,
        )
    )
    acting_student_ids = {r.student_id for r in acting_rows}
    acting_details = [
        ActingPresidentDetails(
            student_id=r.student_id,
            university_id=r.student.student_id,
            name=r.student.user.name,
            assigned_by_user_id=r.assigned_by,
            assigned_at=r.assigned_at,
        )
        for r in acting_rows
    ]

    member_rows = [r for r in role_rows if r.role == OrgRole.MEMBER]
    member_rows.sort(
        key=lambda r: (
            _normalize_utc(r.assigned_at) or datetime.max.replace(tzinfo=timezone.utc),
            r.id or 0,
        )
    )
    member_student_ids = [r.student_id for r in member_rows]
    grants_by_student: dict[int, list[OrganizationPowerGrant]] = defaultdict(list)
    if member_student_ids:
        grant_rows = (
            await session.exec(
                select(OrganizationPowerGrant)
                .where(
                    OrganizationPowerGrant.org_id == org_id,
                    OrganizationPowerGrant.student_id.in_(member_student_ids),
                    OrganizationPowerGrant.revoked_at.is_(None),
                    sa.or_(
                        OrganizationPowerGrant.expires_at.is_(None),
                        OrganizationPowerGrant.expires_at > now_utc,
                    ),
                )
                .order_by(OrganizationPowerGrant.power.asc(), OrganizationPowerGrant.id.asc())
            )
        ).all()
        for g in grant_rows:
            if g.power in POWER_CATALOG:
                grants_by_student[g.student_id].append(g)

    member_details: list[OrgMemberDetailResponse] = []
    for m in member_rows:
        m_grants = grants_by_student.get(m.student_id, [])
        member_details.append(
            OrgMemberDetailResponse(
                student_id=m.student_id,
                university_id=m.student.student_id,
                name=m.student.user.name,
                department=_dept_str(m.student.department),
                year=m.student.year,
                display_title=m.display_title,
                is_also_acting_president=(m.student_id in acting_student_ids),
                assigned_at=m.assigned_at,
                direct_powers=[
                    MemberPowerGrantItem(
                        power=g.power,
                        granted_at=g.granted_at,
                        expires_at=g.expires_at,
                    )
                    for g in m_grants
                ],
                effective_powers=list(
                    compute_effective_org_powers([g.power for g in m_grants])
                ),
            )
        )

    return OrgMemberListResponse(
        org_id=org_id,
        can_manage_members=can_manage,
        president=president_summary,
        acting_presidents=acting_details,
        members=member_details,
    )


async def _add_org_member_tx(
    session: AsyncSession,
    org_id: int,
    caller: User,
    *,
    student_id: int,
    display_title: Optional[str] = None,
    preset_id: Optional[str] = None,
    powers: Optional[Sequence[str]] = None,
    expires_at: Optional[datetime] = None,
    now_utc: Optional[datetime] = None,
) -> tuple[OrganizationRole, Student, bool]:
    """Flush-only transactional helper to add an org MEMBER + initial grants (never commits)."""
    await acquire_org_member_lock(session, org_id, student_id)

    student = (
        await session.exec(
            select(Student)
            .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
            .where(Student.id == student_id)
        )
    ).first()
    if student is None:
        raise NotFoundError(
            "Student not found",
            details={"code": "student_not_found"},
        )
    if student.user is None or not student.user.is_active:
        raise ValidationError(
            "Student account is inactive",
            details={"code": "student_inactive"},
        )

    existing_roles = await _lock_student_org_roles(session, org_id, student_id)
    active_roles = [r for r in existing_roles if r.is_active]
    if any(r.role == OrgRole.PRESIDENT and not r.is_acting for r in active_roles):
        raise ValidationError(
            "Cannot add the organization's president as a regular member",
            details={"code": "cannot_modify_president"},
        )
    if any(r.role == OrgRole.MEMBER for r in active_roles):
        raise ConflictError(
            "Student is already an active member of this organization",
            details={"code": "already_member"},
        )

    is_also_acting = any(
        r.is_active and r.role == OrgRole.PRESIDENT and r.is_acting
        for r in existing_roles
    )

    now = now_utc or datetime.now(timezone.utc)
    member_role = OrganizationRole(
        student_id=student_id,
        org_id=org_id,
        role=OrgRole.MEMBER,
        is_acting=False,
        display_title=display_title,
        assigned_by=caller.id,
        assigned_at=now,
        is_active=True,
    )
    session.add(member_role)

    existing_grants = await _load_unrevoked_grants_for_update(session, org_id, student_id)
    stray_active = await _mark_expired_grants_revoked(session, existing_grants, now)
    if stray_active:
        for g in stray_active:
            g.revoked_at = now
            g.revoked_by = caller.id
            g.revoke_reason = "replaced"
            session.add(g)
        await session.flush()

    if preset_id is not None:
        if preset_id not in POWER_PRESETS:
            raise ValidationError(
                f"Unknown preset_id: {preset_id!r}",
                details={"code": "unknown_preset"},
            )
        initial_powers = sorted(POWER_PRESETS[preset_id].direct_powers)
    elif powers is not None:
        for p in powers:
            if p not in POWER_CATALOG:
                raise ValidationError(
                    f"Unknown or non-grantable power: {p!r}",
                    details={"code": "unknown_power"},
                )
        initial_powers = sorted(set(powers))
    else:
        initial_powers = []

    for power in initial_powers:
        session.add(
            OrganizationPowerGrant(
                org_id=org_id,
                student_id=student_id,
                power=power,
                granted_by=caller.id,
                granted_at=now,
                expires_at=expires_at,
            )
        )

    await session.flush()
    return member_role, student, is_also_acting


async def add_org_member(
    session: AsyncSession,
    org_id: int,
    caller: User,
    request: OrgMemberAddRequest,
) -> OrgMemberDetailResponse:
    """Add (or reactivate) an org MEMBER with optional cosmetic display_title and initial grants."""
    now_utc = datetime.now(timezone.utc)
    member_role, student, is_also_acting = await _add_org_member_tx(
        session,
        org_id,
        caller,
        student_id=request.student_id,
        display_title=request.display_title,
        preset_id=request.preset_id,
        powers=request.powers,
        expires_at=request.expires_at,
        now_utc=now_utc,
    )
    await session.commit()
    await session.refresh(member_role)

    return await _build_member_detail(
        session,
        org_id=org_id,
        member_role=member_role,
        student=student,
        is_also_acting_president=is_also_acting,
        now=now_utc,
    )


async def _update_org_member_title_tx(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    display_title: Optional[str],
) -> tuple[OrganizationRole, bool]:
    """Flush-only transactional helper to update a member's cosmetic title (never commits)."""
    await acquire_org_member_lock(session, org_id, student_id)

    existing_roles = await _lock_student_org_roles(session, org_id, student_id)
    member_role = next(
        (r for r in existing_roles if r.is_active and r.role == OrgRole.MEMBER),
        None,
    )
    if member_role is None:
        raise NotFoundError(
            "Organization member not found",
            details={"code": "member_not_found"},
        )

    is_also_acting = any(
        r.is_active and r.role == OrgRole.PRESIDENT and r.is_acting
        for r in existing_roles
    )

    member_role.display_title = display_title
    session.add(member_role)
    await session.flush()
    return member_role, is_also_acting


async def update_org_member(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    request: OrgMemberUpdateRequest,
) -> OrgMemberDetailResponse:
    """Update an active org member's cosmetic `display_title` without modifying power grants."""
    member_role, is_also_acting = await _update_org_member_title_tx(
        session, org_id, student_id, request.display_title
    )
    await session.commit()
    await session.refresh(member_role)

    student = (
        await session.exec(
            select(Student)
            .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
            .where(Student.id == student_id)
        )
    ).one()

    return await _build_member_detail(
        session,
        org_id=org_id,
        member_role=member_role,
        student=student,
        is_also_acting_president=is_also_acting,
    )


async def _update_org_member_powers_tx(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    caller: User,
    *,
    mode: Literal["replace", "add", "revoke"] = "replace",
    preset_id: Optional[str] = None,
    power_specs: Optional[Sequence[MemberPowerGrantSpec]] = None,
    powers: Optional[Sequence[str]] = None,
    expires_at: Optional[datetime] = None,
    now_utc: Optional[datetime] = None,
) -> tuple[OrganizationRole, bool]:
    """Flush-only transactional helper for `replace`, `add`, and `revoke` power updates."""
    await acquire_org_member_lock(session, org_id, student_id)

    existing_roles = await _lock_student_org_roles(session, org_id, student_id)
    member_role = next(
        (r for r in existing_roles if r.is_active and r.role == OrgRole.MEMBER),
        None,
    )
    if member_role is None:
        raise NotFoundError(
            "Organization member not found",
            details={"code": "member_not_found"},
        )

    is_also_acting = any(
        r.is_active and r.role == OrgRole.PRESIDENT and r.is_acting
        for r in existing_roles
    )

    now = now_utc or datetime.now(timezone.utc)
    existing_grants = await _load_unrevoked_grants_for_update(session, org_id, student_id)
    still_active = await _mark_expired_grants_revoked(session, existing_grants, now)
    active_by_power = {row.power: row for row in still_active}

    if mode == "revoke":
        target_revoke = list(powers or [])
        for p in target_revoke:
            if p not in POWER_CATALOG:
                raise ValidationError(
                    f"Unknown or non-grantable power: {p!r}",
                    details={"code": "unknown_power"},
                )
        revoked_any = False
        for power in sorted(set(target_revoke)):
            row = active_by_power.get(power)
            if row is not None:
                row.revoked_at = now
                row.revoked_by = caller.id
                row.revoke_reason = "revoked"
                session.add(row)
                revoked_any = True
        if revoked_any:
            await session.flush()
        return member_role, is_also_acting

    if preset_id is not None:
        if preset_id not in POWER_PRESETS:
            raise ValidationError(
                f"Unknown preset_id: {preset_id!r}",
                details={"code": "unknown_preset"},
            )
        target: dict[str, Optional[datetime]] = {
            power: expires_at for power in POWER_PRESETS[preset_id].direct_powers
        }
    elif power_specs is not None:
        target = {item.power: item.expires_at for item in power_specs}
    else:
        for p in powers or []:
            if p not in POWER_CATALOG:
                raise ValidationError(
                    f"Unknown or non-grantable power: {p!r}",
                    details={"code": "unknown_power"},
                )
        target = {power: expires_at for power in (powers or [])}

    to_insert: list[tuple[str, Optional[datetime]]] = []
    revoked_any = False

    if mode == "replace":
        for power, row in active_by_power.items():
            if power not in target:
                row.revoked_at = now
                row.revoked_by = caller.id
                row.revoke_reason = "replaced"
                session.add(row)
                revoked_any = True
            else:
                current_exp = _normalize_utc(row.expires_at)
                target_exp = _normalize_utc(target[power])
                if current_exp != target_exp:
                    row.revoked_at = now
                    row.revoked_by = caller.id
                    row.revoke_reason = "expiry_updated"
                    session.add(row)
                    revoked_any = True
                    to_insert.append((power, target[power]))
    else:
        # mode == "add": preserve all active grants outside `target` untouched.
        for power, target_exp_raw in sorted(target.items()):
            existing_row = active_by_power.get(power)
            if existing_row is not None:
                current_exp = _normalize_utc(existing_row.expires_at)
                target_exp = _normalize_utc(target_exp_raw)
                if current_exp != target_exp:
                    existing_row.revoked_at = now
                    existing_row.revoked_by = caller.id
                    existing_row.revoke_reason = "expiry_updated"
                    session.add(existing_row)
                    revoked_any = True
                    to_insert.append((power, target_exp_raw))

    for power in sorted(target.keys()):
        if power not in active_by_power:
            to_insert.append((power, target[power]))

    # Flush revocations before inserts so uq_org_power_grants_active releases replaced keys cleanly.
    if revoked_any:
        await session.flush()

    for power, exp in sorted(to_insert, key=lambda pair: pair[0]):
        session.add(
            OrganizationPowerGrant(
                org_id=org_id,
                student_id=student_id,
                power=power,
                granted_by=caller.id,
                granted_at=now,
                expires_at=exp,
            )
        )

    await session.flush()
    return member_role, is_also_acting


async def replace_org_member_powers(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    caller: User,
    request: OrgMemberPowersReplaceRequest,
) -> OrgMemberDetailResponse:
    """Atomically replace an active member's complete `direct_powers` set in one transaction."""
    now_utc = datetime.now(timezone.utc)
    member_role, is_also_acting = await _update_org_member_powers_tx(
        session,
        org_id,
        student_id,
        caller,
        mode="replace",
        preset_id=request.preset_id,
        power_specs=request.powers,
        expires_at=request.preset_expires_at,
        now_utc=now_utc,
    )
    await session.commit()
    await session.refresh(member_role)

    student = (
        await session.exec(
            select(Student)
            .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
            .where(Student.id == student_id)
        )
    ).one()

    return await _build_member_detail(
        session,
        org_id=org_id,
        member_role=member_role,
        student=student,
        is_also_acting_president=is_also_acting,
        now=now_utc,
    )


async def _remove_org_member_tx(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    caller: User,
    *,
    now_utc: Optional[datetime] = None,
) -> None:
    """Flush-only transactional helper to deactivate a MEMBER and revoke active grants."""
    await acquire_org_member_lock(session, org_id, student_id)

    existing_roles = await _lock_student_org_roles(session, org_id, student_id)
    active_roles = [r for r in existing_roles if r.is_active]
    if any(r.role == OrgRole.PRESIDENT and not r.is_acting for r in active_roles):
        raise ValidationError(
            "Cannot remove the organization's president",
            details={"code": "cannot_remove_president"},
        )
    if any(r.role == OrgRole.PRESIDENT and r.is_acting for r in active_roles):
        raise ConflictError(
            "Revoke acting president status before removing this member.",
            details={"code": "acting_president_active"},
        )

    now = now_utc or datetime.now(timezone.utc)
    for role in existing_roles:
        if role.is_active and role.role == OrgRole.MEMBER:
            role.is_active = False
            role.deactivated_at = now
            session.add(role)

    existing_grants = await _load_unrevoked_grants_for_update(session, org_id, student_id)
    still_active = await _mark_expired_grants_revoked(session, existing_grants, now)
    for row in still_active:
        row.revoked_at = now
        row.revoked_by = caller.id
        row.revoke_reason = "member_removed"
        session.add(row)

    await session.flush()


async def remove_org_member(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    caller: User,
) -> None:
    """Idempotently deactivate an org MEMBER and atomically revoke all active power grants."""
    await _remove_org_member_tx(session, org_id, student_id, caller)
    await session.commit()


async def _assign_acting_president_tx(
    session: AsyncSession,
    org_id: int,
    caller: User,
    student_id: int,
    *,
    now_utc: Optional[datetime] = None,
) -> OrganizationRole:
    """Flush-only transactional helper to appoint a student as Acting President."""
    target = (
        await session.exec(
            select(Student)
            .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
            .where(Student.id == student_id)
        )
    ).first()
    if target is None:
        raise NotFoundError(
            "Student not found",
            details={"code": "student_not_found"},
        )
    if target.user is None or not target.user.is_active:
        raise ValidationError(
            "Student account is inactive",
            details={"code": "student_inactive"},
        )
    if target.user_id == caller.id:
        raise ValidationError(
            "The organization's president cannot be assigned as acting president",
            details={"code": "cannot_assign_self_acting"},
        )
    assert target.id is not None

    await acquire_org_member_lock(session, org_id, target.id)

    existing_roles = await _lock_student_org_roles(session, org_id, target.id)
    if any(r.is_active and r.role == OrgRole.PRESIDENT and not r.is_acting for r in existing_roles):
        raise ValidationError(
            "The organization's president cannot be assigned as acting president",
            details={"code": "cannot_assign_president_acting"},
        )
    existing_acting = next(
        (r for r in existing_roles if r.is_active and r.role == OrgRole.PRESIDENT and r.is_acting),
        None,
    )
    if existing_acting is not None:
        return existing_acting

    now = now_utc or datetime.now(timezone.utc)
    acting_role = OrganizationRole(
        student_id=target.id,
        org_id=org_id,
        role=OrgRole.PRESIDENT,
        is_acting=True,
        is_active=True,
        assigned_by=caller.id,
        assigned_at=now,
    )
    session.add(acting_role)
    await session.flush()
    return acting_role


async def _revoke_acting_president_tx(
    session: AsyncSession,
    org_id: int,
    student_id: int,
    *,
    now_utc: Optional[datetime] = None,
) -> None:
    """Flush-only transactional helper to revoke Acting President status (preserves MEMBER/grants)."""
    await acquire_org_member_lock(session, org_id, student_id)

    now = now_utc or datetime.now(timezone.utc)
    existing_roles = await _lock_student_org_roles(session, org_id, student_id)
    changed = False
    for role in existing_roles:
        if role.is_active and role.role == OrgRole.PRESIDENT and role.is_acting:
            role.is_active = False
            role.deactivated_at = now
            session.add(role)
            changed = True
    if changed:
        await session.flush()


async def list_org_power_audit(
    session: AsyncSession,
    org_id: int,
    *,
    student_id: Optional[int] = None,
    limit: int = 30,
) -> OrgPowerAuditResponse:
    """Return power grant/revocation audit history ordered by latest activity timestamp DESC."""
    activity_ts = sa.func.greatest(
        OrganizationPowerGrant.granted_at,
        sa.func.coalesce(
            OrganizationPowerGrant.revoked_at,
            OrganizationPowerGrant.granted_at,
        ),
    )

    stmt = (
        select(OrganizationPowerGrant)
        .options(
            selectinload(OrganizationPowerGrant.student)  # pyright: ignore[reportArgumentType]
            .selectinload(Student.user),  # pyright: ignore[reportArgumentType]
            selectinload(OrganizationPowerGrant.granted_by_user),  # pyright: ignore[reportArgumentType]
            selectinload(OrganizationPowerGrant.revoked_by_user),  # pyright: ignore[reportArgumentType]
        )
        .where(OrganizationPowerGrant.org_id == org_id)
    )
    if student_id is not None:
        stmt = stmt.where(OrganizationPowerGrant.student_id == student_id)

    stmt = stmt.order_by(activity_ts.desc(), OrganizationPowerGrant.id.desc()).limit(limit)
    rows = (await session.exec(stmt)).all()

    return OrgPowerAuditResponse(
        org_id=org_id,
        entries=[
            OrgPowerAuditEntry(
                id=int(row.id),
                student_id=row.student_id,
                student_name=row.student.user.name,
                university_id=row.student.student_id,
                power=row.power,
                granted_by_user_id=row.granted_by,
                granted_by_name=(
                    row.granted_by_user.name if row.granted_by_user is not None else None
                ),
                granted_at=row.granted_at,
                expires_at=row.expires_at,
                revoked_by_user_id=row.revoked_by,
                revoked_by_name=(
                    row.revoked_by_user.name if row.revoked_by_user is not None else None
                ),
                revoked_at=row.revoked_at,
                revoke_reason=row.revoke_reason,
            )
            for row in rows
            if row.id is not None
        ],
    )
