"""Versioned canonical action schema catalog (`GET /api/messaging/assistant/action-schema`).

Single source of truth generated from `TypeAdapter(V2Action).json_schema()` plus
declarative `ui_hints` covering all 31 `V2Action` types and the 8 generic field editors.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import types
import typing
from typing import Any, Literal, Optional, get_args, get_origin

from pydantic import BaseModel, TypeAdapter

from app.schemas.ai_tools_v2 import V2Action

ACTION_SCHEMA_VERSION = "2027-01-01.1"

FieldEditorKind = Literal[
    "text",
    "longtext",
    "capacity",
    "datetime",
    "offset",
    "choice",
    "toggle",
    "entities",
]

VALID_FIELD_EDITORS: frozenset[str] = frozenset(
    {"text", "longtext", "capacity", "datetime", "offset", "choice", "toggle", "entities"}
)

ActionFamily = Literal[
    "activity-bundle",
    "schedule",
    "group-ops",
    "attendance",
    "org-governance",
]


def _field(
    path: str,
    label: str,
    tab: str,
    order: int,
    editor: FieldEditorKind,
    *,
    presets: Optional[list[Any]] = None,
    visible_when: Optional[dict[str, Any]] = None,
    paired_waitlist_toggle_path: Optional[str] = None,
    paired_waitlist_max_path: Optional[str] = None,
    lock_when_missing_powers: Optional[list[str]] = None,
    help_text: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "path": path,
        "label": label,
        "tab": tab,
        "order": order,
        "editor": editor,
        "presets": presets,
        "visible_when": visible_when,
        "paired_waitlist_toggle_path": paired_waitlist_toggle_path,
        "paired_waitlist_max_path": paired_waitlist_max_path,
        "lock_when_missing_powers": lock_when_missing_powers,
        "help_text": help_text,
    }


def _tabs(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"id": tab_id, "label": tab_label} for tab_id, tab_label in pairs]


ACTION_UI_HINTS: dict[str, dict[str, Any]] = {
    # ------------------------------------------------------------------
    # Family 1: activity-bundle
    # ------------------------------------------------------------------
    "create_activity_bundle": {
        "family": "activity-bundle",
        "title": "Create activity",
        "tabs": _tabs(("event", "Event"), ("spots", "Spots"), ("announcement", "Announcement")),
        "fields": [
            _field("title", "Title", "event", 10, "text", lock_when_missing_powers=["activity.create"]),
            _field(
                "activity_type",
                "Activity type",
                "event",
                20,
                "choice",
                presets=["GENERAL", "COMPETITION", "WORKSHOP", "SEMINAR", "VOLUNTEER"],
            ),
            _field("description", "Description", "event", 30, "longtext"),
            _field("category", "Category", "event", 40, "text"),
            _field("role_label", "Host role", "event", 50, "text"),
            _field("sessions[].session_date", "Session date", "event", 60, "text"),
            _field("sessions[].start_time", "Start time", "event", 70, "datetime"),
            _field("sessions[].end_time", "End time", "event", 80, "datetime"),
            _field("sessions[].location", "Location", "event", 90, "text"),
            _field("create_group", "Create activity group", "event", 100, "toggle"),
            _field("publish_children", "Publish linked roles", "event", 110, "toggle"),
            _field(
                "entry_mode",
                "Entry mode",
                "spots",
                10,
                "choice",
                presets=["REGISTERED", "WALK_IN"],
            ),
            _field(
                "registration_mode",
                "Registration mode",
                "spots",
                20,
                "choice",
                presets=["INDIVIDUAL", "TEAM"],
            ),
            _field(
                "max_participants",
                "Participants",
                "spots",
                30,
                "capacity",
                presets=[20, 40, 60, 100],
                visible_when={"path": "registration_mode", "equals": "INDIVIDUAL"},
                paired_waitlist_toggle_path="has_waitlist",
                paired_waitlist_max_path="waitlist_max",
            ),
            _field(
                "has_waitlist",
                "Waitlist",
                "spots",
                40,
                "toggle",
                visible_when={"path": "registration_mode", "equals": "INDIVIDUAL"},
            ),
            _field(
                "waitlist_max",
                "Waitlist cap",
                "spots",
                50,
                "capacity",
                presets=[10, 20, 30, 50],
                visible_when={"path": "has_waitlist", "equals": True},
            ),
            _field(
                "max_teams",
                "Teams",
                "spots",
                60,
                "capacity",
                presets=[8, 12, 16, 24],
                visible_when={"path": "registration_mode", "equals": "TEAM"},
                paired_waitlist_max_path="max_waitlisted_teams",
            ),
            _field(
                "team_size_min",
                "Min team size",
                "spots",
                70,
                "capacity",
                presets=[2, 3, 4, 5],
                visible_when={"path": "registration_mode", "equals": "TEAM"},
            ),
            _field(
                "team_size_max",
                "Max team size",
                "spots",
                80,
                "capacity",
                presets=[2, 3, 4, 5],
                visible_when={"path": "registration_mode", "equals": "TEAM"},
            ),
            _field(
                "max_waitlisted_teams",
                "Waitlisted teams",
                "spots",
                90,
                "capacity",
                presets=[2, 4, 8],
                visible_when={"path": "registration_mode", "equals": "TEAM"},
            ),
            _field("registration_open", "Registration opens", "spots", 100, "datetime"),
            _field("registration_close", "Registration closes", "spots", 110, "datetime"),
            _field("requires_approval", "Require organizer approval", "spots", 120, "toggle"),
            _field(
                "priority_departments",
                "Priority departments",
                "spots",
                130,
                "entities",
                presets=["CST", "IET", "AI", "EIE", "OTHERS"],
            ),
            _field(
                "priority_academic_levels",
                "Priority academic levels",
                "spots",
                140,
                "entities",
                presets=["BACHELOR", "MASTER", "PHD"],
            ),
            _field("related_roles[].role_label", "Role name", "spots", 150, "text"),
            _field(
                "related_roles[].max_participants",
                "Role participants",
                "spots",
                160,
                "capacity",
                presets=[20, 40, 60, 100],
                paired_waitlist_toggle_path="related_roles[].has_waitlist",
                paired_waitlist_max_path="related_roles[].waitlist_max",
            ),
            _field("related_roles[].has_waitlist", "Role waitlist", "spots", 170, "toggle"),
            _field("related_roles[].waitlist_max", "Role waitlist cap", "spots", 180, "capacity"),
            _field(
                "post_publish_notice.conversation_ids",
                "Target groups",
                "announcement",
                10,
                "entities",
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "post_publish_notice.title",
                "Announcement title",
                "announcement",
                20,
                "text",
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "post_publish_notice.text",
                "Announcement body",
                "announcement",
                30,
                "longtext",
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "post_publish_notice.include_created_group",
                "Also post to new activity group",
                "announcement",
                40,
                "toggle",
                visible_when={"path": "create_group", "equals": True},
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "post_publish_notice.save_as_knowledge",
                "Save for group assistant",
                "announcement",
                50,
                "toggle",
                lock_when_missing_powers=["group_notice.send"],
            ),
        ],
    },
    "update_activity": {
        "family": "activity-bundle",
        "title": "Update activity",
        "tabs": _tabs(("event", "Event"), ("spots", "Spots")),
        "fields": [
            _field("patch.title", "Title", "event", 10, "text", lock_when_missing_powers=["activity.edit"]),
            _field("patch.description", "Description", "event", 20, "longtext", lock_when_missing_powers=["activity.edit"]),
            _field("patch.category", "Category", "event", 30, "text", lock_when_missing_powers=["activity.edit"]),
            _field(
                "patch.type",
                "Activity type",
                "event",
                40,
                "choice",
                presets=["GENERAL", "COMPETITION", "WORKSHOP", "SEMINAR", "VOLUNTEER"],
                lock_when_missing_powers=["activity.edit"],
            ),
            _field("patch.role_label", "Role label", "event", 50, "text", lock_when_missing_powers=["activity.edit"]),
            _field(
                "patch.entry_mode",
                "Entry mode",
                "spots",
                10,
                "choice",
                presets=["REGISTERED", "WALK_IN"],
                lock_when_missing_powers=["activity.edit"],
            ),
            _field(
                "patch.max_participants",
                "Participants",
                "spots",
                20,
                "capacity",
                presets=[20, 40, 60, 100],
                paired_waitlist_toggle_path="patch.has_waitlist",
                paired_waitlist_max_path="patch.waitlist_max",
                lock_when_missing_powers=["activity.edit"],
            ),
            _field("patch.has_waitlist", "Waitlist", "spots", 30, "toggle", lock_when_missing_powers=["activity.edit"]),
            _field("patch.waitlist_max", "Waitlist cap", "spots", 40, "capacity", presets=[10, 20, 30], lock_when_missing_powers=["activity.edit"]),
            _field("patch.registration_open", "Registration opens", "spots", 50, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("patch.registration_close", "Registration closes", "spots", 60, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("patch.requires_approval", "Require organizer approval", "spots", 70, "toggle", lock_when_missing_powers=["activity.edit"]),
        ],
    },
    "publish_activity": {
        "family": "activity-bundle",
        "title": "Publish activity",
        "tabs": _tabs(("event", "Event"), ("announcement", "Announcement")),
        "fields": [
            _field("create_group", "Create activity group", "event", 10, "toggle", lock_when_missing_powers=["activity.publish"]),
            _field("publish_children", "Publish linked roles", "event", 20, "toggle", lock_when_missing_powers=["activity.publish"]),
            _field(
                "post_publish_notice.conversation_ids",
                "Target groups",
                "announcement",
                10,
                "entities",
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field("post_publish_notice.title", "Announcement title", "announcement", 20, "text", lock_when_missing_powers=["group_notice.send"]),
            _field("post_publish_notice.text", "Announcement body", "announcement", 30, "longtext", lock_when_missing_powers=["group_notice.send"]),
            _field("post_publish_notice.include_created_group", "Also post to new activity group", "announcement", 40, "toggle", lock_when_missing_powers=["group_notice.send"]),
            _field("post_publish_notice.save_as_knowledge", "Save for group assistant", "announcement", 50, "toggle", lock_when_missing_powers=["group_notice.send"]),
        ],
    },
    "add_session": {
        "family": "activity-bundle",
        "title": "Add session",
        "tabs": _tabs(("event", "Session")),
        "fields": [
            _field("session.session_date", "Date", "event", 10, "text", lock_when_missing_powers=["activity.edit"]),
            _field("session.start_time", "Start time", "event", 20, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("session.end_time", "End time", "event", 30, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("session.location", "Location", "event", 40, "text", lock_when_missing_powers=["activity.edit"]),
        ],
    },
    "update_session": {
        "family": "activity-bundle",
        "title": "Update session",
        "tabs": _tabs(("event", "Session")),
        "fields": [
            _field("session_id", "Session", "event", 5, "entities", lock_when_missing_powers=["activity.edit"]),
            _field("session.session_date", "Date", "event", 10, "text", lock_when_missing_powers=["activity.edit"]),
            _field("session.start_time", "Start time", "event", 20, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("session.end_time", "End time", "event", 30, "datetime", lock_when_missing_powers=["activity.edit"]),
            _field("session.location", "Location", "event", 40, "text", lock_when_missing_powers=["activity.edit"]),
        ],
    },
    "delete_session": {
        "family": "activity-bundle",
        "title": "Remove session",
        "tabs": _tabs(("event", "Session")),
        "fields": [
            _field("session_id", "Session", "event", 10, "entities", lock_when_missing_powers=["activity.edit"]),
        ],
    },
    # ------------------------------------------------------------------
    # Family 2: schedule
    # ------------------------------------------------------------------
    "schedule_action": {
        "family": "schedule",
        "title": "Schedule action",
        "tabs": _tabs(("schedule", "Schedule"), ("details", "Details")),
        "fields": [
            _field("title", "Step title", "schedule", 10, "text"),
            _field("trigger.run_at", "Run at", "schedule", 20, "datetime", visible_when={"path": "trigger.type", "equals": "at_time"}),
            _field(
                "trigger.anchor",
                "Relative anchor",
                "schedule",
                30,
                "choice",
                presets=[
                    "activity_start",
                    "activity_end",
                    "registration_open",
                    "registration_close",
                    "session_start",
                    "session_end",
                ],
                visible_when={"path": "trigger.type", "equals": "relative_to_event"},
            ),
            _field(
                "trigger.offset_minutes",
                "Offset",
                "schedule",
                40,
                "offset",
                presets=[-1440, -180, -60, -30, 0, 15],
                visible_when={"path": "trigger.type", "equals": "relative_to_event"},
            ),
            _field(
                "trigger.delay_minutes",
                "Delay after previous step",
                "schedule",
                50,
                "offset",
                presets=[0, 5, 15, 30, 60],
                visible_when={"path": "trigger.type", "equals": "after_schedule"},
            ),
            _field(
                "stale_policy",
                "If activity changes",
                "details",
                10,
                "choice",
                presets=["pause_on_change", "auto_shift_only"],
            ),
            _field(
                "action.conversation_ids",
                "Target groups",
                "details",
                20,
                "entities",
                visible_when={"path": "action.type", "equals": "post_group_notice"},
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "action.title",
                "Notice title",
                "details",
                30,
                "text",
                visible_when={"path": "action.type", "equals": "post_group_notice"},
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "action.text",
                "Notice body",
                "details",
                40,
                "longtext",
                visible_when={"path": "action.type", "equals": "post_group_notice"},
                lock_when_missing_powers=["group_notice.send"],
            ),
            _field(
                "action.create_group",
                "Create activity group",
                "details",
                50,
                "toggle",
                visible_when={"path": "action.type", "equals": "publish_activity"},
                lock_when_missing_powers=["activity.publish"],
            ),
        ],
    },
    "reschedule_scheduled_action": {
        "family": "schedule",
        "title": "Reschedule action",
        "tabs": _tabs(("schedule", "Schedule"), ("details", "Details")),
        "fields": [
            _field("trigger.run_at", "New time", "schedule", 10, "datetime", visible_when={"path": "trigger.type", "equals": "at_time"}),
            _field(
                "trigger.anchor",
                "Relative anchor",
                "schedule",
                20,
                "choice",
                presets=[
                    "activity_start",
                    "activity_end",
                    "registration_open",
                    "registration_close",
                    "session_start",
                    "session_end",
                ],
                visible_when={"path": "trigger.type", "equals": "relative_to_event"},
            ),
            _field(
                "trigger.offset_minutes",
                "Offset",
                "schedule",
                30,
                "offset",
                presets=[-1440, -180, -60, -30, 0, 15],
                visible_when={"path": "trigger.type", "equals": "relative_to_event"},
            ),
            _field("delay_minutes", "Delay after parent step", "schedule", 40, "offset", presets=[0, 5, 15, 30, 60]),
            _field("updated_notice_title", "Updated notice title", "details", 10, "text"),
            _field("updated_notice_text", "Updated notice text", "details", 20, "longtext"),
        ],
    },
    "cancel_scheduled_action": {
        "family": "schedule",
        "title": "Cancel scheduled action",
        "tabs": _tabs(("schedule", "Schedule")),
        "fields": [
            _field("scheduled_action_id", "Scheduled action", "schedule", 10, "entities"),
        ],
    },
    "resume_scheduled_action": {
        "family": "schedule",
        "title": "Resume scheduled action",
        "tabs": _tabs(("schedule", "Schedule"), ("details", "Details")),
        "fields": [
            _field("trigger.run_at", "New time", "schedule", 10, "datetime", visible_when={"path": "trigger.type", "equals": "at_time"}),
            _field(
                "trigger.anchor",
                "Relative anchor",
                "schedule",
                15,
                "choice",
                presets=[
                    "activity_start",
                    "activity_end",
                    "registration_open",
                    "registration_close",
                    "session_start",
                    "session_end",
                ],
                visible_when={"path": "trigger.type", "equals": "relative_to_event"},
            ),
            _field("trigger.offset_minutes", "Offset", "schedule", 20, "offset", visible_when={"path": "trigger.type", "equals": "relative_to_event"}),
            _field("updated_notice_title", "Updated notice title", "details", 10, "text"),
            _field("updated_notice_text", "Updated notice text", "details", 20, "longtext"),
        ],
    },
    # ------------------------------------------------------------------
    # Family 3: group-ops
    # ------------------------------------------------------------------
    "post_group_notice": {
        "family": "group-ops",
        "title": "Post group notice",
        "tabs": _tabs(("announcement", "Announcement"), ("knowledge", "Assistant memory")),
        "fields": [
            _field("conversation_ids", "Target groups", "announcement", 10, "entities", lock_when_missing_powers=["group_notice.send"]),
            _field("title", "Title", "announcement", 20, "text", lock_when_missing_powers=["group_notice.send"]),
            _field("text", "Message", "announcement", 30, "longtext", lock_when_missing_powers=["group_notice.send"]),
            _field("save_as_knowledge", "Save for group assistant", "knowledge", 10, "toggle", lock_when_missing_powers=["group_notice.send"]),
            _field("knowledge_topic", "Memory topic", "knowledge", 20, "text", visible_when={"path": "save_as_knowledge", "equals": True}, lock_when_missing_powers=["group_notice.send"]),
            _field("knowledge_statement", "Memory statement", "knowledge", 30, "longtext", visible_when={"path": "save_as_knowledge", "equals": True}, lock_when_missing_powers=["group_notice.send"]),
        ],
    },
    "answer_group_escalation": {
        "family": "group-ops",
        "title": "Answer group question",
        "tabs": _tabs(("reply", "Reply"), ("knowledge", "Assistant memory")),
        "fields": [
            _field("reply_text", "Reply", "reply", 10, "longtext", lock_when_missing_powers=["group_assistant.manage"]),
            _field("post_reply_to_group", "Post reply to group", "reply", 20, "toggle", lock_when_missing_powers=["group_assistant.manage"]),
            _field("save_to_knowledge", "Remember for assistant", "knowledge", 10, "toggle", lock_when_missing_powers=["group_assistant.manage"]),
            _field("knowledge_topic", "Memory topic", "knowledge", 20, "text", visible_when={"path": "save_to_knowledge", "equals": True}, lock_when_missing_powers=["group_assistant.manage"]),
            _field("knowledge_statement", "Memory statement", "knowledge", 30, "longtext", visible_when={"path": "save_to_knowledge", "equals": True}, lock_when_missing_powers=["group_assistant.manage"]),
        ],
    },
    "resolve_group_conflict": {
        "family": "group-ops",
        "title": "Resolve conflict",
        "tabs": _tabs(("resolution", "Resolution")),
        "fields": [
            _field("group_id", "Group", "resolution", 5, "entities", lock_when_missing_powers=["group_assistant.manage"]),
            _field("conflict_id", "Conflict", "resolution", 8, "entities", lock_when_missing_powers=["group_assistant.manage"]),
            _field(
                "resolution_action",
                "Resolution",
                "resolution",
                10,
                "choice",
                presets=["choose_item", "confirm_core"],
                lock_when_missing_powers=["group_assistant.manage"],
            ),
            _field(
                "winning_item_id",
                "Winning statement",
                "resolution",
                15,
                "entities",
                visible_when={"path": "resolution_action", "equals": "choose_item"},
                lock_when_missing_powers=["group_assistant.manage"],
            ),
            _field("post_clarification_to_group", "Post clarification to group", "resolution", 20, "toggle", lock_when_missing_powers=["group_assistant.manage"]),
            _field(
                "clarification_text",
                "Clarification",
                "resolution",
                30,
                "longtext",
                visible_when={"path": "post_clarification_to_group", "equals": True},
                lock_when_missing_powers=["group_assistant.manage"],
            ),
        ],
    },
    "dismiss_group_escalation": {
        "family": "group-ops",
        "title": "Dismiss question",
        "tabs": _tabs(("details", "Details")),
        "fields": [
            _field("escalation_id", "Question", "details", 10, "entities", lock_when_missing_powers=["group_assistant.manage"]),
        ],
    },
    "add_group_knowledge": {
        "family": "group-ops",
        "title": "Add assistant memory",
        "tabs": _tabs(("knowledge", "Memory")),
        "fields": [
            _field("group_ids", "Groups", "knowledge", 10, "entities", lock_when_missing_powers=["group_assistant.manage"]),
            _field("topic", "Topic", "knowledge", 20, "text", lock_when_missing_powers=["group_assistant.manage"]),
            _field("statement", "Statement", "knowledge", 30, "longtext", lock_when_missing_powers=["group_assistant.manage"]),
            _field("status", "Status", "knowledge", 40, "choice", presets=["answer", "pending"], lock_when_missing_powers=["group_assistant.manage"]),
        ],
    },
    "update_group_knowledge": {
        "family": "group-ops",
        "title": "Update assistant memory",
        "tabs": _tabs(("knowledge", "Memory")),
        "fields": [
            _field("topic", "Topic", "knowledge", 10, "text", lock_when_missing_powers=["group_assistant.manage"]),
            _field("statement", "Statement", "knowledge", 20, "longtext", lock_when_missing_powers=["group_assistant.manage"]),
            _field("status", "Status", "knowledge", 30, "choice", presets=["answer", "pending"], lock_when_missing_powers=["group_assistant.manage"]),
        ],
    },
    "remove_group_knowledge": {
        "family": "group-ops",
        "title": "Remove assistant memory",
        "tabs": _tabs(("knowledge", "Memory")),
        "fields": [
            _field("item_id", "Memory item", "knowledge", 10, "entities", lock_when_missing_powers=["group_assistant.manage"]),
        ],
    },
    # ------------------------------------------------------------------
    # Family 4: attendance
    # ------------------------------------------------------------------
    "create_attendance_window": {
        "family": "attendance",
        "title": "Create attendance window",
        "tabs": _tabs(("window", "Check-in window")),
        "fields": [
            _field(
                "attendance_mode",
                "Check-in mode",
                "window",
                10,
                "choice",
                presets=["STATIC_QR", "VOLUNTEER"],
                lock_when_missing_powers=["attendance.manage"],
            ),
            _field("is_live", "Open immediately", "window", 20, "toggle", lock_when_missing_powers=["attendance.manage"]),
            _field(
                "duration_minutes",
                "Duration (minutes)",
                "window",
                30,
                "offset",
                presets=[15, 30, 45, 60],
                visible_when={"path": "is_live", "equals": True},
                lock_when_missing_powers=["attendance.manage"],
            ),
            _field("opens_at", "Opens at", "window", 40, "datetime", visible_when={"path": "is_live", "equals": False}, lock_when_missing_powers=["attendance.manage"]),
            _field("closes_at", "Closes at", "window", 50, "datetime", visible_when={"path": "is_live", "equals": False}, lock_when_missing_powers=["attendance.manage"]),
        ],
    },
    "extend_attendance_window": {
        "family": "attendance",
        "title": "Extend attendance window",
        "tabs": _tabs(("window", "Check-in window")),
        "fields": [
            _field(
                "additional_minutes",
                "Extra minutes",
                "window",
                10,
                "offset",
                presets=[10, 15, 30, 60],
                lock_when_missing_powers=["attendance.manage"],
            ),
        ],
    },
    "activate_attendance_window": {
        "family": "attendance",
        "title": "Activate attendance window",
        "tabs": _tabs(("window", "Check-in window")),
        "fields": [
            _field("window_id", "Window", "window", 10, "entities", lock_when_missing_powers=["attendance.manage"]),
        ],
    },
    "deactivate_attendance_window": {
        "family": "attendance",
        "title": "Close attendance window",
        "tabs": _tabs(("window", "Check-in window")),
        "fields": [
            _field("window_id", "Window", "window", 10, "entities", lock_when_missing_powers=["attendance.manage"]),
        ],
    },
    "assign_session_volunteers": {
        "family": "attendance",
        "title": "Assign volunteers",
        "tabs": _tabs(("volunteers", "Volunteers")),
        "fields": [
            _field("student_ids", "Volunteers", "volunteers", 10, "entities", lock_when_missing_powers=["volunteer.manage"]),
        ],
    },
    "remove_session_volunteer": {
        "family": "attendance",
        "title": "Remove volunteer",
        "tabs": _tabs(("volunteers", "Volunteers")),
        "fields": [
            _field("student_id", "Volunteer", "volunteers", 10, "entities", lock_when_missing_powers=["volunteer.manage"]),
        ],
    },
    # ------------------------------------------------------------------
    # Family 5: org-governance
    # ------------------------------------------------------------------
    "add_org_member": {
        "family": "org-governance",
        "title": "Add team member",
        "tabs": _tabs(("member", "Member")),
        "fields": [
            _field("student_id", "Student", "member", 5, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("display_title", "Role title", "member", 10, "text", lock_when_missing_powers=["org.manage_members"]),
            _field("preset_id", "Permission preset", "member", 20, "choice", lock_when_missing_powers=["org.manage_members"]),
            _field("powers", "Powers", "member", 30, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("expires_at", "Expires at", "member", 40, "datetime", lock_when_missing_powers=["org.manage_members"]),
        ],
    },
    "update_org_member_powers": {
        "family": "org-governance",
        "title": "Update member powers",
        "tabs": _tabs(("member", "Powers")),
        "fields": [
            _field("student_id", "Member", "member", 5, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("mode", "Change mode", "member", 10, "choice", presets=["replace", "add", "revoke"], lock_when_missing_powers=["org.manage_members"]),
            _field("preset_id", "Permission preset", "member", 20, "choice", lock_when_missing_powers=["org.manage_members"]),
            _field("powers", "Powers", "member", 30, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("expires_at", "Expires at", "member", 40, "datetime", lock_when_missing_powers=["org.manage_members"]),
        ],
    },
    "update_org_member_title": {
        "family": "org-governance",
        "title": "Update member title",
        "tabs": _tabs(("member", "Member")),
        "fields": [
            _field("student_id", "Member", "member", 5, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("display_title", "Role title", "member", 10, "text", lock_when_missing_powers=["org.manage_members"]),
        ],
    },
    "remove_org_member": {
        "family": "org-governance",
        "title": "Remove team member",
        "tabs": _tabs(("member", "Member")),
        "fields": [
            _field("student_id", "Member", "member", 10, "entities", lock_when_missing_powers=["org.manage_members"]),
        ],
    },
    "assign_acting_president": {
        "family": "org-governance",
        "title": "Assign acting president",
        "tabs": _tabs(("member", "Leadership")),
        "fields": [
            _field("student_id", "Student", "member", 10, "entities", lock_when_missing_powers=["org.real_president"]),
        ],
    },
    "revoke_acting_president": {
        "family": "org-governance",
        "title": "Revoke acting president",
        "tabs": _tabs(("member", "Leadership")),
        "fields": [
            _field("student_id", "Student", "member", 10, "entities", lock_when_missing_powers=["org.real_president"]),
        ],
    },
    "add_org_group_leader": {
        "family": "org-governance",
        "title": "Add group leader",
        "tabs": _tabs(("member", "Groups")),
        "fields": [
            _field("student_id", "Student", "member", 5, "entities", lock_when_missing_powers=["org.manage_members"]),
            _field("conversation_ids", "Groups", "member", 10, "entities", lock_when_missing_powers=["org.manage_members"]),
        ],
    },
    "submit_president_request": {
        "family": "org-governance",
        "title": "Request president approval",
        "tabs": _tabs(("request", "Request"), ("details", "Details")),
        "fields": [
            _field("reason", "Reason for request", "request", 10, "longtext"),
            _field(
                "requested_action.conversation_ids",
                "Target groups",
                "details",
                10,
                "entities",
                visible_when={"path": "requested_action.type", "equals": "post_group_notice"},
            ),
            _field(
                "requested_action.title",
                "Title",
                "details",
                20,
                "text",
                visible_when={"path": "requested_action.type", "equals": "post_group_notice"},
            ),
            _field(
                "requested_action.text",
                "Message",
                "details",
                30,
                "longtext",
                visible_when={"path": "requested_action.type", "equals": "post_group_notice"},
            ),
            _field(
                "requested_action.preset_id",
                "Requested preset",
                "details",
                40,
                "choice",
                visible_when={"path": "requested_action.type", "equals": "grant_org_member_powers"},
            ),
            _field(
                "requested_action.powers",
                "Requested powers",
                "details",
                50,
                "entities",
                visible_when={"path": "requested_action.type", "equals": "grant_org_member_powers"},
            ),
        ],
    },
}


def _unwrap_candidate_models(annotation: Any) -> list[type[BaseModel]]:
    """Unwrap Optional / Union / Annotated / list wrappers to find candidate Pydantic models."""
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        return _unwrap_candidate_models(get_args(annotation)[0])
    if origin in (typing.Union, types.UnionType):
        found: list[type[BaseModel]] = []
        for arg in get_args(annotation):
            if arg is type(None):
                continue
            found.extend(_unwrap_candidate_models(arg))
        return found
    if origin in (list, tuple, set, frozenset):
        args = get_args(annotation)
        return _unwrap_candidate_models(args[0]) if args else []
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return []


def resolve_pydantic_field_path(model_cls: type[BaseModel], path: str) -> bool:
    """Return True iff every segment of `path` exists on `model_cls` (or its nested union models)."""
    segments = [seg.rstrip("[]") for seg in path.split(".") if seg]
    if not segments:
        return False
    current_models: list[type[BaseModel]] = [model_cls]
    for idx, seg in enumerate(segments):
        is_last = idx == len(segments) - 1
        next_models: list[type[BaseModel]] = []
        matched = False
        for candidate in current_models:
            if seg not in candidate.model_fields:
                continue
            matched = True
            if not is_last:
                ann = candidate.model_fields[seg].annotation
                next_models.extend(_unwrap_candidate_models(ann))
        if not matched:
            return False
        if not is_last:
            if not next_models:
                return False
            current_models = next_models
    return True


def get_v2_action_models_by_type() -> dict[str, type[BaseModel]]:
    """Return mapping of discriminator `type` string -> Pydantic model class for all 31 V2Actions."""
    union_inner = get_args(V2Action)[0]
    models: dict[str, type[BaseModel]] = {}
    for cls in get_args(union_inner):
        if isinstance(cls, type) and issubclass(cls, BaseModel):
            lit_args = get_args(cls.model_fields["type"].annotation)
            if lit_args:
                models[str(lit_args[0])] = cls
    return models


@lru_cache(maxsize=1)
def get_action_schema_payload() -> dict[str, Any]:
    """Build normalized versioned action-schema catalog from `TypeAdapter(V2Action)`."""
    raw_schema = TypeAdapter(V2Action).json_schema(mode="validation")
    defs: dict[str, Any] = dict(raw_schema.get("$defs") or {})
    mapping: dict[str, str] = dict(
        (raw_schema.get("discriminator") or {}).get("mapping") or {}
    )

    actions: dict[str, dict[str, Any]] = {}
    for action_type in sorted(mapping):
        ref = mapping[action_type]
        def_name = ref.split("/")[-1]
        action_schema = defs.get(def_name, {"$ref": ref})
        hints = ACTION_UI_HINTS.get(action_type)
        if hints is None:
            raise RuntimeError(f"Missing ui_hints entry for V2Action type {action_type!r}")
        actions[action_type] = {
            "type": action_type,
            "schema": action_schema,
            "ui_hints": hints,
        }

    return {
        "schema_version": ACTION_SCHEMA_VERSION,
        "actions": actions,
        "defs": defs,
    }


@lru_cache(maxsize=1)
def get_action_schema_bytes_and_etag() -> tuple[bytes, str]:
    """Return canonical UTF-8 JSON bytes and deterministic strong ETag for the action catalog."""
    payload = get_action_schema_payload()
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()[:24]
    return encoded, f'"{digest}"'


def etag_matches_if_none_match(if_none_match: Optional[str], current_etag: str) -> bool:
    """Evaluate HTTP `If-None-Match` header against `current_etag` (weak/strong/wildcard)."""
    if not if_none_match:
        return False
    target = current_etag.strip()
    if target.startswith("W/"):
        target = target[2:].strip()
    for part in if_none_match.split(","):
        token = part.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == target:
            return True
    return False
