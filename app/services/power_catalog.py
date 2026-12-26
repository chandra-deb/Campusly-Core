"""Central V3 operational POWER_CATALOG, implication closure, and UX presets.

Single source of truth conforming strictly to `core-org-powers-v3.md` §1.
`personal_assistant.use` is a derived meta-power computed dynamically by
`PermissionService` and is NEVER allowed in `organization_power_grants`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

PowerRiskLevel = Literal["low", "medium", "high"]

# Derived meta-power (NEVER stored in organization_power_grants)
POWER_PERSONAL_ASSISTANT_USE = "personal_assistant.use"

# 11 Live Operational Powers (10 in V3-M1 + group_notice.send in V3-M2)
POWER_ACTIVITY_READ_INTERNAL = "activity.read_internal"
POWER_ACTIVITY_CREATE = "activity.create"
POWER_ACTIVITY_EDIT = "activity.edit"
POWER_ACTIVITY_PUBLISH = "activity.publish"
POWER_ATTENDANCE_READ_STATS = "attendance.read_stats"
POWER_ATTENDANCE_MANAGE = "attendance.manage"
POWER_VOLUNTEER_MANAGE = "volunteer.manage"
POWER_REGISTRATION_READ = "registration.read"
POWER_REGISTRATION_REVIEW = "registration.review"
POWER_GROUP_ASSISTANT_MANAGE = "group_assistant.manage"
POWER_GROUP_NOTICE_SEND = "group_notice.send"


@dataclass(frozen=True)
class PowerDefinition:
    """Metadata and implication edges for a single live operational power."""

    id: str
    category: str
    label: str
    description: str
    implies: tuple[str, ...]
    risk_level: PowerRiskLevel


@dataclass(frozen=True)
class PowerPreset:
    """Pure macro bundle expanding to explicit atomic operational power grants."""

    id: str
    label: str
    description: str
    direct_powers: tuple[str, ...]
    effective_powers: tuple[str, ...]


_POWER_DEFINITIONS: tuple[PowerDefinition, ...] = (
    PowerDefinition(
        id=POWER_ACTIVITY_READ_INTERNAL,
        category="activities",
        label="View internal activities",
        description="View drafts, internal settings, sessions, and registration counts",
        implies=(),
        risk_level="low",
    ),
    PowerDefinition(
        id=POWER_ACTIVITY_CREATE,
        category="activities",
        label="Create draft activities",
        description=(
            "Create new draft activities (note: adding/editing sessions separately "
            "requires activity.edit; activity_drafter preset grants both)"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="medium",
    ),
    PowerDefinition(
        id=POWER_ACTIVITY_EDIT,
        category="activities",
        label="Edit activities & sessions",
        description=(
            "Edit draft/live activities, manage sessions, registration settings, "
            "and reviewers"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="medium",
    ),
    PowerDefinition(
        id=POWER_ACTIVITY_PUBLISH,
        category="activities",
        label="Publish activities",
        description="Publish draft activities and open them to students",
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="high",
    ),
    PowerDefinition(
        id=POWER_ATTENDANCE_READ_STATS,
        category="attendance",
        label="View attendance stats",
        description=(
            "View check-in reports, window/session stats, student attendance progress, "
            "and org participation lookup"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="low",
    ),
    PowerDefinition(
        id=POWER_ATTENDANCE_MANAGE,
        category="attendance",
        label="Manage attendance windows",
        description="Create, activate, deactivate, extend, and delete check-in windows",
        implies=(POWER_ATTENDANCE_READ_STATS, POWER_ACTIVITY_READ_INTERNAL),
        risk_level="medium",
    ),
    PowerDefinition(
        id=POWER_VOLUNTEER_MANAGE,
        category="volunteers",
        label="Manage session volunteers",
        description="Assign and remove session volunteers and view volunteer scan stats",
        implies=(POWER_ATTENDANCE_READ_STATS, POWER_ACTIVITY_READ_INTERNAL),
        risk_level="medium",
    ),
    PowerDefinition(
        id=POWER_REGISTRATION_READ,
        category="registrations",
        label="View applications & roster",
        description=(
            "View pending/approved/waitlisted registrations, roster list, "
            "and questionnaire answers"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="low",
    ),
    PowerDefinition(
        id=POWER_REGISTRATION_REVIEW,
        category="registrations",
        label="Review applications",
        description="Approve or reject student activity applications",
        implies=(POWER_REGISTRATION_READ, POWER_ACTIVITY_READ_INTERNAL),
        risk_level="high",
    ),
    PowerDefinition(
        id=POWER_GROUP_ASSISTANT_MANAGE,
        category="group_assistant",
        label="Manage group assistant",
        description=(
            "Create/enable/link/unlink org group assistants, draft DM replies, and manage "
            "group assistant settings, knowledge, escalations, and conflicts (in Leader Panel "
            "and Personal DM) for org groups you belong to"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="medium",
    ),
    PowerDefinition(
        id=POWER_GROUP_NOTICE_SEND,
        category="group_assistant",
        label="Publish group notices",
        description=(
            "Draft and publish official organization notices into org groups you lead"
        ),
        implies=(POWER_ACTIVITY_READ_INTERNAL,),
        risk_level="high",
    ),
)

POWER_CATALOG: dict[str, PowerDefinition] = {
    defn.id: defn for defn in _POWER_DEFINITIONS
}

ALL_OPERATIONAL_POWERS: tuple[str, ...] = tuple(sorted(POWER_CATALOG.keys()))
ALL_OPERATIONAL_POWERS_SET: frozenset[str] = frozenset(ALL_OPERATIONAL_POWERS)
ALL_KNOWN_POWERS_SET: frozenset[str] = ALL_OPERATIONAL_POWERS_SET | {
    POWER_PERSONAL_ASSISTANT_USE
}
ALL_FULL_ORG_POWERS: tuple[str, ...] = tuple(sorted(ALL_KNOWN_POWERS_SET))


def is_valid_operational_power(power: str) -> bool:
    """Return True iff `power` is a live operational power storable in `organization_power_grants`."""
    return power in POWER_CATALOG


def expand_implied_powers(direct_powers: Iterable[str]) -> frozenset[str]:
    """Compute the transitive implication closure of `direct_powers` against `POWER_CATALOG`.

    Unknown power strings (and derived `personal_assistant.use`) are defensively ignored.
    """
    effective: set[str] = set()
    frontier: list[str] = []
    for raw in direct_powers:
        if raw in POWER_CATALOG and raw not in effective:
            effective.add(raw)
            frontier.append(raw)

    while frontier:
        current = frontier.pop()
        for implied in POWER_CATALOG[current].implies:
            if implied in POWER_CATALOG and implied not in effective:
                effective.add(implied)
                frontier.append(implied)

    return frozenset(effective)


def compute_effective_org_powers(direct_powers: Iterable[str]) -> tuple[str, ...]:
    """Return alphabetically sorted effective powers for a member, including derived `personal_assistant.use` iff non-empty."""
    effective = expand_implied_powers(direct_powers)
    if not effective:
        return ()
    return tuple(sorted(effective | {POWER_PERSONAL_ASSISTANT_USE}))


def _make_preset(
    *,
    preset_id: str,
    label: str,
    description: str,
    direct_powers: tuple[str, ...],
) -> PowerPreset:
    for p in direct_powers:
        if p not in POWER_CATALOG:
            raise ValueError(f"Preset {preset_id!r} references unknown power {p!r}")
    return PowerPreset(
        id=preset_id,
        label=label,
        description=description,
        direct_powers=direct_powers,
        effective_powers=tuple(sorted(expand_implied_powers(direct_powers))),
    )


_POWER_PRESET_LIST: tuple[PowerPreset, ...] = (
    _make_preset(
        preset_id="event_ops",
        label="Event Ops",
        description=(
            "Run live check-in windows, volunteers, attendance stats, "
            "and view registered roster"
        ),
        direct_powers=(
            POWER_ATTENDANCE_MANAGE,
            POWER_REGISTRATION_READ,
            POWER_VOLUNTEER_MANAGE,
        ),
    ),
    _make_preset(
        preset_id="applications_reviewer",
        label="Applications Reviewer",
        description="View and approve/reject student applications",
        direct_powers=(POWER_REGISTRATION_REVIEW,),
    ),
    _make_preset(
        preset_id="activity_drafter",
        label="Activity Drafter",
        description="Draft and edit activities & sessions without publishing",
        direct_powers=(POWER_ACTIVITY_CREATE, POWER_ACTIVITY_EDIT),
    ),
    _make_preset(
        preset_id="event_manager",
        label="Event Manager",
        description=(
            "Full operational management across activities, attendance, "
            "reviews, and group assistant"
        ),
        direct_powers=(
            POWER_ACTIVITY_CREATE,
            POWER_ACTIVITY_EDIT,
            POWER_ACTIVITY_PUBLISH,
            POWER_ATTENDANCE_MANAGE,
            POWER_VOLUNTEER_MANAGE,
            POWER_REGISTRATION_REVIEW,
            POWER_GROUP_ASSISTANT_MANAGE,
            POWER_GROUP_NOTICE_SEND,
        ),
    ),
)

POWER_PRESETS: dict[str, PowerPreset] = {p.id: p for p in _POWER_PRESET_LIST}
POWER_CATALOG_LIST: tuple[PowerDefinition, ...] = _POWER_DEFINITIONS
POWER_PRESETS_LIST: tuple[PowerPreset, ...] = _POWER_PRESET_LIST
