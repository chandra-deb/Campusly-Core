"""
Related Activity Service - implicit grouping of independently managed activities.

Linking is organizational metadata and navigation only. This service never
touches registrations, waitlists, attendance, awards, Redis, or lifecycle.

Concurrency discipline (ALL membership mutations go through this service):
- Activity rows are locked with SELECT ... FOR UPDATE, one at a time in
  ascending ID order, so concurrent links cannot deadlock.
- State is re-read under the lock (populate_existing) - ORM values loaded by
  permission dependencies may be stale. This relies on READ COMMITTED (the
  PostgreSQL default): under REPEATABLE READ the snapshot taken by the earlier
  permission reads would hide newer commits even after the lock is acquired.
- Groups are retained when they become empty or singleton (a documented V1
  decision; the frontend relies on the singleton state to offer "Leave group").
- Groups are never merged, deleted, or moved implicitly in V1.
"""
from typing import Optional

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_group import ActivityGroup
from app.schemas.related_activity import (
    LinkCandidateInfoResponse,
    LinkCandidatesResponse,
    RelatedActivitiesResponse,
    RelatedActivityInfoResponse,
    RelatedActivityLinkResponse,
)


class RelatedActivityService:
    """Queries and transactions for activity groups."""

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    @staticmethod
    async def _lock_activity(session: AsyncSession, activity_id: int) -> Activity:
        """Lock one activity row and refresh its state from the database."""
        stmt = (
            select(Activity)
            .where(Activity.id == activity_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await session.exec(stmt)
        activity = result.first()
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        return activity

    @staticmethod
    def _order_by_start_date(stmt):
        """Start date ascending, null dates last, then ID for stable pagination."""
        return stmt.order_by(
            col(Activity.start_date).is_(None),
            col(Activity.start_date).asc(),
            col(Activity.id).asc(),
        )

    # =========================================================================
    # QUERIES
    # =========================================================================

    @staticmethod
    async def list_related_activities(
        session: AsyncSession,
        activity: Activity,
        skip: int = 0,
        limit: int = 20,
    ) -> RelatedActivitiesResponse:
        """List the other members of the activity's group."""
        assert activity.id is not None, "Activity must have an ID"

        if activity.group_id is None:
            return RelatedActivitiesResponse(
                activity_id=activity.id,
                group_id=None,
                total=0,
                related_activities=[],
            )

        scope = (
            col(Activity.group_id) == activity.group_id,
            col(Activity.id) != activity.id,
        )

        total = (
            await session.exec(select(func.count()).select_from(Activity).where(*scope))
        ).one()

        stmt = RelatedActivityService._order_by_start_date(
            select(Activity).where(*scope)
        )
        rows = (await session.exec(stmt.offset(skip).limit(limit))).all()

        return RelatedActivitiesResponse(
            activity_id=activity.id,
            group_id=activity.group_id,
            total=total,
            related_activities=[
                RelatedActivityInfoResponse(
                    id=a.id,  # type: ignore[arg-type]
                    title=a.title,
                    status=a.status,
                    start_date=a.start_date,
                    end_date=a.end_date,
                )
                for a in rows
            ],
        )

    @staticmethod
    async def list_link_candidates(
        session: AsyncSession,
        activity: Activity,
        q: Optional[str] = None,
        skip: int = 0,
        limit: int = 20,
    ) -> LinkCandidatesResponse:
        """
        Advisory picker of same-organization activities that can be linked.

        - Excludes the source and its current group members.
        - Grouped source: only ungrouped candidates (groups are never merged).
        - Ungrouped source: grouped candidates allowed (source joins their group).
        """
        assert activity.id is not None, "Activity must have an ID"

        conditions = [
            col(Activity.org_id) == activity.org_id,
            col(Activity.id) != activity.id,
        ]
        if activity.group_id is not None:
            # Different groups can't be merged, and same-group members are
            # already linked -> only ungrouped activities are eligible.
            conditions.append(col(Activity.group_id).is_(None))

        if q and q.strip():
            term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            conditions.append(col(Activity.title).ilike(f"%{term}%", escape="\\"))

        total = (
            await session.exec(select(func.count()).select_from(Activity).where(*conditions))
        ).one()

        stmt = RelatedActivityService._order_by_start_date(
            select(Activity).where(*conditions)
        )
        rows = (await session.exec(stmt.offset(skip).limit(limit))).all()

        return LinkCandidatesResponse(
            activity_id=activity.id,
            group_id=activity.group_id,
            total=total,
            candidates=[
                LinkCandidateInfoResponse(
                    id=a.id,  # type: ignore[arg-type]
                    title=a.title,
                    status=a.status,
                    start_date=a.start_date,
                    end_date=a.end_date,
                    group_id=a.group_id,
                )
                for a in rows
            ],
        )

    # =========================================================================
    # MUTATIONS
    # =========================================================================

    @staticmethod
    async def link_activities(
        session: AsyncSession,
        source_id: int,
        target_id: int,
        linked_by_user_id: Optional[str] = None,
    ) -> RelatedActivityLinkResponse:
        """
        Link two activities into one group (see plan section 2 link table).

        Permissions are verified by the caller's dependency. This method
        re-checks state and invariants under row locks.
        """
        if source_id == target_id:
            raise ValidationError("An activity cannot be linked to itself")

        # Lock in ascending ID order to avoid deadlocks between concurrent links
        locked: dict[int, Activity] = {}
        for activity_id in sorted((source_id, target_id)):
            locked[activity_id] = await RelatedActivityService._lock_activity(
                session, activity_id
            )
        source, target = locked[source_id], locked[target_id]

        if source.org_id != target.org_id:
            raise ValidationError("Activities must belong to the same organization to be linked")

        # Same group -> idempotent no-op
        if source.group_id is not None and source.group_id == target.group_id:
            return RelatedActivityLinkResponse(
                activity_id=source_id,
                related_activity_id=target_id,
                group_id=source.group_id,
            )

        if source.group_id is not None and target.group_id is not None:
            raise ConflictError(
                "Both activities already belong to different groups. "
                "Unlink one of them first; groups are never merged automatically."
            )

        try:
            if source.group_id is None and target.group_id is None:
                group = ActivityGroup(org_id=source.org_id, created_by=linked_by_user_id)
                session.add(group)
                await session.flush()
                assert group.id is not None, "Group must have an ID after flush"
                group_id = group.id
            else:
                group_id = source.group_id if source.group_id is not None else target.group_id
                assert group_id is not None

            source.group_id = group_id
            target.group_id = group_id
            session.add(source)
            session.add(target)
            await session.commit()
        except Exception:
            await session.rollback()
            raise

        return RelatedActivityLinkResponse(
            activity_id=source_id,
            related_activity_id=target_id,
            group_id=group_id,
        )

    @staticmethod
    async def unlink_activity(session: AsyncSession, activity_id: int) -> None:
        """
        Remove only this activity from its group. Idempotent.

        Only this activity's `group_id` changes. Other members, registrations,
        attendance, awards, and Redis state are untouched. The group record is
        retained even if it becomes empty or a singleton.
        """
        activity = await RelatedActivityService._lock_activity(session, activity_id)

        if activity.group_id is None:
            # Nothing to change; release the row lock taken above.
            await session.commit()
            return

        try:
            activity.group_id = None
            session.add(activity)
            await session.commit()
        except Exception:
            await session.rollback()
            raise
