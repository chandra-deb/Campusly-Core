"""Typed synchronous team commands. Actor identities always come from auth."""
from datetime import datetime, date
from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
StudentID = Annotated[int, Field(strict=True, gt=0)]
Roster = Annotated[list[StudentID], Field(min_length=1)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TeamCreate(Command):
    name: Name
    member_student_ids: Roster


class TeamVersion(Command):
    expected_version: int = Field(gt=0)


class TeamAddMembers(TeamVersion):
    student_ids: Roster


class AdminBase(TeamVersion):
    reason: Reason


class MinimumSizePolicy(AdminBase):
    retain_confirmed_under_minimum: bool = False
    cancel_if_under_minimum: bool = False

    @model_validator(mode='after')
    def exclusive_policy(self):
        if self.retain_confirmed_under_minimum and self.cancel_if_under_minimum:
            raise ValueError('Choose either cancellation or retention, not both')
        return self


class AdminRemove(MinimumSizePolicy):
    action: Literal["remove_member"]
    student_id: StudentID
    retain_confirmed_under_minimum: bool = False
    cancel_if_under_minimum: bool = False


class AdminAdd(AdminBase):
    action: Literal["add_member"]
    student_ids: Roster


class AdminReplaceLeader(MinimumSizePolicy):
    action: Literal["replace_leader"]
    leader_student_id: StudentID
    remove_old_leader: bool = False
    retain_confirmed_under_minimum: bool = False
    cancel_if_under_minimum: bool = False


class AdminCancel(AdminBase):
    action: Literal["cancel_team"]


class AdminConfirm(AdminBase):
    action: Literal["confirm_team"]


class AdminReinstate(AdminBase):
    action: Literal["reinstate_team"]
    member_student_ids: Roster
    leader_student_id: StudentID


AdminAction = Annotated[Union[AdminRemove, AdminAdd, AdminReplaceLeader, AdminCancel, AdminConfirm, AdminReinstate], Field(discriminator="action")]


class TeamMember(BaseModel):
    student_id: int
    name: str
    university_id: str
    department: str
    membership_id: int
    joined_at: datetime


class TeamActions(BaseModel):
    can_add_members: bool = False
    can_leave: bool = False
    can_remove_members: bool = False
    can_withdraw_team: bool = False
    can_administer: bool = False


class TeamResponse(BaseModel):
    team_id: int
    activity_id: int
    activity_title: str
    activity_status: str
    activity_start_date: datetime | None = None
    activity_end_date: datetime | None = None
    name: str
    status: Literal["CONFIRMED", "GRACE", "WAITLISTED", "WITHDRAWN", "CANCELLED", "EXPIRED"]
    version: int
    leader_student_id: int | None
    members: list[TeamMember]
    member_count: int
    team_size_min: int
    team_size_max: int
    complete: bool
    queue_position: int | None = None
    promotion_eligible: bool
    grace_started_at: datetime | None = None
    grace_expires_at: datetime | None = None
    withdrawal_deadline: datetime
    membership_locked: bool
    server_time: datetime
    minimum_size_waiver_event_id: str | None = None
    ended_at: datetime | None = None
    end_reason: str | None = None
    historical_view: bool = False
    actions: TeamActions


class MyTeamResponse(BaseModel):
    student_id: int
    team: TeamResponse | None = None
    latest_ended: TeamResponse | None = None
    can_create_team: bool = False
    withdrawal_deadline: datetime
    membership_locked: bool
    server_time: datetime


class TeamListResponse(BaseModel):
    teams: list[TeamResponse]
    next_cursor: int | None = None


class TeamCandidate(BaseModel):
    student_id: int
    name: str
    university_id: str
    department: str
    selectable: bool
    unavailability_code: Literal["MEMBER_INELIGIBLE", "STUDENT_ALREADY_IN_TEAM"] | None = None


class TeamCandidatesResponse(BaseModel):
    candidates: list[TeamCandidate]


class TeamEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    event_sequence: int
    id: str
    team_id: int | None
    activity_id: int
    event_type: str
    actor_user_id: str | None
    actor_snapshot: dict
    affected_student_ids: list[int]
    before_state: dict
    after_state: dict
    reason: str | None
    effective_at: datetime
    recorded_at: datetime
    request_id: str | None
    is_administrative_override: bool


class TeamEventsResponse(BaseModel):
    events: list[TeamEventResponse]
    next_cursor: int | None = None


class TeamActivityCancellation(Command):
    reason: Reason


class TeamScheduleCorrection(Command):
    reason: Reason
    operation: Literal['create', 'update', 'delete']
    session_id: int | None = Field(None, gt=0)
    session_date: date | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    location: str | None = Field(None, max_length=500)
    registration_open: datetime | None = None
    registration_close: datetime | None = None

    @model_validator(mode='after')
    def validate_operation(self):
        if self.operation in ('update', 'delete') and self.session_id is None:
            raise ValueError('session_id is required for update/delete')
        if self.operation == 'create' and 'session_id' in self.model_fields_set:
            raise ValueError('create does not accept session_id')
        session_fields = {'session_date', 'start_time', 'end_time', 'location'}
        if self.operation == 'delete' and session_fields & self.model_fields_set:
            raise ValueError('delete does not accept session date, times or location')
        if self.operation != 'delete':
            if self.session_date is None or self.start_time is None or self.end_time is None:
                raise ValueError('session_date, start_time and end_time are required for create/update')
            from app.utils.datetime_utils import ensure_timezone_aware
            if ensure_timezone_aware(self.end_time) <= ensure_timezone_aware(self.start_time):
                raise ValueError('end_time must be after start_time')
        return self


class TeamErrorResponse(BaseModel):
    error: str
    message: str
    details: dict | None = None
