"""Resolve the "current" activity and session for an organization.

The rule is purely time-based: start/end times decide what is current, never the
``status`` field and never an ID supplied by a model. This is new code only; it
composes existing service methods and does not modify them.
"""

from datetime import datetime, timezone
from typing import Callable, Optional

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ValidationError
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.services.activity_service import ActivityService
from app.utils.datetime_utils import ensure_timezone_aware


class CurrentActivityService:
    """Business logic for current/upcoming activity and session resolution."""

    @staticmethod
    def _pick(
        items: list,
        start_of: Callable,
        end_of: Callable,
        now: datetime,
        *,
        ambiguous_message: Optional[str] = None,
        tiebreaker: Optional[Callable] = None,
    ):
        """Pick a currently-running item, else the next upcoming one.

        Ties for an activity are ambiguous and are rejected so we never guess.
        Session ties are resolved deterministically (session number, then id).
        """
        candidates = []
        for item in items:
            start = ensure_timezone_aware(start_of(item))
            end = ensure_timezone_aware(end_of(item))
            if start is not None and end is not None:
                candidates.append((start, end, item))

        if not candidates:
            return None

        running = [c for c in candidates if c[0] <= now <= c[1]]
        if running:
            chosen_start = max(c[0] for c in running)
            tied = [c for c in running if c[0] == chosen_start]
        else:
            upcoming = [c for c in candidates if c[0] > now]
            if not upcoming:
                return None  # all start times are in the past
            chosen_start = min(c[0] for c in upcoming)
            tied = [c for c in upcoming if c[0] == chosen_start]

        if len(tied) > 1:
            if ambiguous_message is not None:
                raise ValidationError(ambiguous_message)
            if tiebreaker is not None:
                return min((c[2] for c in tied), key=tiebreaker)
        return tied[0][2]

    @staticmethod
    async def resolve_for_org(
        session: AsyncSession,
        org_id: int,
        now: Optional[datetime] = None,
        activity_id: Optional[int] = None,
    ) -> tuple[Optional[Activity], Optional[ActivitySession]]:
        """Return the current/upcoming activity and its relevant session.

        ``activity_id`` is an explicit override (the model may provide it); when
        absent the resolver infers everything from start/end times. Returns
        ``(None, None)`` when there is no candidate.
        """
        current_time = ensure_timezone_aware(now) or datetime.now(timezone.utc)

        if activity_id is not None:
            explicit = await session.get(Activity, activity_id)
            if explicit is None or explicit.org_id != org_id:
                raise ValidationError(
                    f"Activity {activity_id} not found in organization {org_id}"
                )
            activities = [explicit]
        else:
            activities = await ActivityService.list_activities(
                session, limit=1000, org_id=org_id
            )
            # Drafts without dates are naturally excluded; status is ignored.
            activities = [
                a for a in activities if a.start_date and a.end_date
            ]

        activity = CurrentActivityService._pick(
            activities,
            lambda a: a.start_date,
            lambda a: a.end_date,
            current_time,
            ambiguous_message=(
                "Multiple activities are equally current/upcoming; "
                "specify activity_id explicitly."
            ),
        )
        if activity is None:
            return None, None

        result = await session.exec(
            select(ActivitySession).where(ActivitySession.activity_id == activity.id)
        )
        sessions = list(result.all())
        chosen_session = CurrentActivityService._pick(
            sessions,
            lambda s: s.start_time,
            lambda s: s.end_time,
            current_time,
            tiebreaker=lambda s: (s.session_number or 0, s.id or 0),
        )
        return activity, chosen_session
