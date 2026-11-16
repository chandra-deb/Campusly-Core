"""
Block service - business logic for organization-level student blocks.

A president blocks students from registering for the organization's upcoming
activities. A block ends by time (`expires_at`), by count (`max_activities`
org activities have closed registration), or both - whichever comes first.

Source of truth: PostgreSQL (block_batches / student_blocks / serves).
Fast copy:       Redis, one HASH per organization:

    org:{org_id}:blocks         HASH  student_id -> {"reason": str, "expires_at": iso|null}
    org:{org_id}:blocks:warmed  "1"   (separate flag: an org with zero blocks has no hash)

Design rules:
- Redis is always REBUILT from Postgres (DEL + HSET + flag in one MULTI pipeline).
  Rebuilding avoids partial-update bugs and the data is tiny.
- Reads FAIL CLOSED: a missing cache never means "nobody is blocked" - we fall
  back to Postgres and re-warm.
- Time expiry is exact at read time (entries carry `expires_at`); the sweeper only
  does housekeeping.
- Count expiry is driven by `_apply_count_expiry`, which is idempotent: it derives
  "which activities have closed" from the DB and inserts serve rows with
  ON CONFLICT DO NOTHING, so duplicate/missed scheduler runs are safe.
"""
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

import redis.asyncio as redis
from redis.exceptions import RedisError
from sqlalchemy import exists, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import async_session_maker
from app.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.block import BlockBatch, BlockBatchActivityServe, StudentBlock
from app.models.enums import (
    ActivityStatus,
    BlockStatus,
    RegistrationStatus,
    UserRegistrationState,
)
from app.models.student import Student
from app.models.user import User
from app.schemas.activity import StudentRegistrationStatusResponse
from app.schemas.block import (
    ActiveBlockInfoResponse,
    ActiveBlocksResponse,
    BlockBatchInfoResponse,
    BlockCandidateInfoResponse,
    BlockCandidatesResponse,
    BlockCreateRequest,
    BlockCreateResponse,
    BlockedStudentInfoResponse,
    MAX_SOURCE_ACTIVITIES,
    UnblockResponse,
)
from app.utils.datetime_utils import ensure_timezone_aware

logger = logging.getLogger(__name__)

BLOCK_CACHE_TTL_SECONDS = 60 * 60 * 24 * 10  # 10 days

# Activities that can "use up" a slot of a block. Drafts and cancelled
# activities never opened registration to students, so they do not count.
COUNTABLE_ACTIVITY_STATUSES = (
    ActivityStatus.PUBLISHED,
    ActivityStatus.ACTIVE,
    ActivityStatus.COMPLETED,
    ActivityStatus.ARCHIVED,
)


def _hash_key(org_id: int) -> str:
    return f"org:{org_id}:blocks"


def _warmed_key(org_id: int) -> str:
    return f"org:{org_id}:blocks:warmed"


def _not_time_expired(at: datetime):
    """SQL condition: the batch has no time limit, or it has not been reached at `at`."""
    return or_(col(BlockBatch.expires_at).is_(None), col(BlockBatch.expires_at) > at)


@asynccontextmanager
async def _session_scope(session: Optional[AsyncSession]):
    """Use the caller's session if given, otherwise open (and close) our own."""
    if session is not None:
        yield session
    else:
        async with async_session_maker() as own_session:
            yield own_session


class BlockService:
    """Service for managing organization student blocks."""

    # =========================================================================
    # REDIS: warm / read
    # =========================================================================

    @staticmethod
    async def _fetch_active_entries(
        session: AsyncSession, org_id: int, now: datetime
    ) -> dict[int, dict]:
        """Active, not-time-expired blocks of an org as {student_id: {reason, expires_at}}."""
        stmt = (
            select(StudentBlock.student_id, BlockBatch.reason, BlockBatch.expires_at)
            .join(BlockBatch, col(BlockBatch.id) == col(StudentBlock.batch_id))
            .where(StudentBlock.organization_id == org_id)
            .where(StudentBlock.status == BlockStatus.ACTIVE)
            .where(_not_time_expired(now))
        )
        rows = (await session.exec(stmt)).all()
        entries: dict[int, dict] = {}
        for student_id, reason, expires_at in rows:
            expires = ensure_timezone_aware(expires_at)
            entries[student_id] = {
                "reason": reason,
                "expires_at": expires.isoformat() if expires else None,
            }
        return entries

    @staticmethod
    async def warm_org_blocks(
        session: AsyncSession, redis_client: redis.Redis, org_id: int
    ) -> None:
        """
        Rebuild the org's block hash from Postgres.
        DEL + HSET + warmed flag happen in one MULTI/EXEC, so readers never
        see a half-built hash.
        """
        entries = await BlockService._fetch_active_entries(
            session, org_id, datetime.now(timezone.utc)
        )
        hash_key = _hash_key(org_id)

        pipe = redis_client.pipeline(transaction=True)
        pipe.delete(hash_key)
        if entries:
            pipe.hset(
                hash_key,
                mapping={str(sid): json.dumps(value) for sid, value in entries.items()},
            )
            pipe.expire(hash_key, BLOCK_CACHE_TTL_SECONDS)
        pipe.set(_warmed_key(org_id), "1", ex=BLOCK_CACHE_TTL_SECONDS)
        await pipe.execute()

    @staticmethod
    async def _rewarm_safely(
        session: AsyncSession, redis_client: redis.Redis, org_id: int
    ) -> None:
        """
        Rebuild Redis after a DB commit. Postgres is already correct at this point,
        so a Redis failure must not fail the request. We drop the warmed flag so
        the next read falls back to Postgres and re-warms.
        """
        try:
            await BlockService.warm_org_blocks(session, redis_client, org_id)
        except Exception:
            logger.exception("Failed to rebuild block cache for org %s", org_id)
            try:
                await redis_client.delete(_warmed_key(org_id))
            except Exception:
                logger.exception("Failed to invalidate block cache flag for org %s", org_id)

    @staticmethod
    async def _warm_with_optional_session(
        session: Optional[AsyncSession], redis_client: redis.Redis, org_id: int
    ) -> None:
        async with _session_scope(session) as scoped:
            await BlockService.warm_org_blocks(scoped, redis_client, org_id)

    @staticmethod
    async def get_block_reason_from_db(
        session: Optional[AsyncSession],
        org_id: int,
        student_id: int,
        at: Optional[datetime] = None,
    ) -> Optional[str]:
        """
        Authoritative block check against Postgres.

        If `at` is given, only a block that already existed at that moment counts
        (used by the registration worker: a block created AFTER the student
        registered must not void the registration).
        """
        moment = at or datetime.now(timezone.utc)
        stmt = (
            select(BlockBatch.reason)
            .join(StudentBlock, col(StudentBlock.batch_id) == col(BlockBatch.id))
            .where(StudentBlock.organization_id == org_id)
            .where(StudentBlock.student_id == student_id)
            .where(StudentBlock.status == BlockStatus.ACTIVE)
            .where(_not_time_expired(moment))
        )
        if at is not None:
            stmt = stmt.where(StudentBlock.created_at <= at)
        async with _session_scope(session) as scoped:
            return (await scoped.exec(stmt)).first()

    @staticmethod
    async def get_block_reason(
        session: Optional[AsyncSession],
        redis_client: redis.Redis,
        org_id: int,
        student_id: int,
    ) -> Optional[str]:
        """
        The ONE place that answers "is this student blocked by this org?".
        Used by both display (/for-student) and enforcement (register_atomic).

        Fast path: HGET from Redis. If the org's cache is cold, warm it from
        Postgres. If Redis itself fails, fail closed by asking Postgres.
        """
        now = datetime.now(timezone.utc)
        try:
            if not await redis_client.get(_warmed_key(org_id)):
                await BlockService._warm_with_optional_session(session, redis_client, org_id)
            raw = await redis_client.hget(_hash_key(org_id), str(student_id))
        except RedisError:
            logger.warning("Redis unavailable for block check, falling back to DB", exc_info=True)
            return await BlockService.get_block_reason_from_db(session, org_id, student_id)

        if not raw:
            return None

        entry = json.loads(raw)
        expires_at = entry.get("expires_at")
        if expires_at and datetime.fromisoformat(expires_at) <= now:
            return None  # time-expired; the sweeper will tidy up the DB row
        return entry.get("reason")

    @staticmethod
    async def assert_not_blocked(
        session: Optional[AsyncSession],
        redis_client: redis.Redis,
        org_id: int,
        student_id: int,
    ) -> None:
        """Raise AuthorizationError (403) if the student is blocked by the org."""
        reason = await BlockService.get_block_reason(session, redis_client, org_id, student_id)
        if reason:
            raise AuthorizationError(
                f"You are blocked from registering for this organization's activities. Reason: {reason}",
                details={"block_reason": reason},
            )

    @staticmethod
    async def assert_not_blocked_db(
        session: AsyncSession, org_id: int, student_id: int
    ) -> None:
        """DB-only variant for low-traffic paths (applications, legacy registration)."""
        reason = await BlockService.get_block_reason_from_db(session, org_id, student_id)
        if reason:
            raise AuthorizationError(
                f"You are blocked from registering for this organization's activities. Reason: {reason}",
                details={"block_reason": reason},
            )

    @staticmethod
    def apply_block_to_status(
        status_response: StudentRegistrationStatusResponse,
        block_reason: Optional[str],
    ) -> StudentRegistrationStatusResponse:
        """
        Display side of a block: set `block_reason` and force the registration
        actions off so the client never shows a button that is going to fail.

        Only applies to students who could otherwise still register
        (NOT_REGISTERED). Students who already hold a registration, a waitlist
        spot or an application keep their state untouched (blocks never affect
        existing registrations), so they never see a block banner here.
        """
        if not block_reason:
            return status_response
        if status_response.user_state != UserRegistrationState.NOT_REGISTERED:
            return status_response
        status_response.block_reason = block_reason
        status_response.actions.can_register = False
        status_response.actions.can_apply = False
        status_response.actions.can_join_waitlist = False
        return status_response

    @staticmethod
    async def get_activity_org_id(redis_client: redis.Redis, activity_id: int) -> int:
        """
        Resolve an activity's org for configs cached before `org_id` was added to
        the config hash. Tries the cached details JSON, then Postgres.
        """
        try:
            details_json = await redis_client.get(f"activity:{activity_id}:details")
            if details_json:
                org_id = json.loads(details_json).get("org_id")
                if org_id is not None:
                    return int(org_id)
        except RedisError:
            logger.warning("Redis unavailable while resolving org for activity %s", activity_id)

        async with async_session_maker() as session:
            org_id = (
                await session.exec(select(Activity.org_id).where(Activity.id == activity_id))
            ).first()
        if org_id is None:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        return org_id

    # =========================================================================
    # STUDENT LOOKUPS
    # =========================================================================

    @staticmethod
    async def _load_student_infos(
        session: AsyncSession, student_ids: list[int]
    ) -> dict[int, BlockedStudentInfoResponse]:
        if not student_ids:
            return {}
        stmt = (
            select(Student, User.name)
            .join(User, col(User.id) == col(Student.user_id))
            .where(col(Student.id).in_(student_ids))
        )
        infos: dict[int, BlockedStudentInfoResponse] = {}
        for student, name in (await session.exec(stmt)).all():
            assert student.id is not None, "Student ID should not be None for existing student"
            infos[student.id] = BlockedStudentInfoResponse(
                student_id=student.id,
                university_id=student.student_id,
                name=name,
                department=student.department.value,
                year=student.year,
            )
        return infos

    @staticmethod
    async def _validate_activities_belong_to_org(
        session: AsyncSession, org_id: int, activity_ids: list[int]
    ) -> None:
        rows = (
            await session.exec(
                select(Activity.id)
                .where(col(Activity.id).in_(activity_ids))
                .where(Activity.org_id == org_id)
            )
        ).all()
        missing = sorted(set(activity_ids) - set(rows))
        if missing:
            raise NotFoundError(
                f"Activities not found in this organization: {', '.join(map(str, missing))}"
            )

    @staticmethod
    async def _registered_by_activity(
        session: AsyncSession, activity_ids: list[int]
    ) -> dict[int, list[int]]:
        """student_id -> [activity_ids] for REGISTERED registrations only."""
        from app.services.team_registration_service import ensure_team_registration_current
        for activity_id in sorted(activity_ids):
            await ensure_team_registration_current(session, activity_id)
        stmt = (
            select(ActivityRegistration.student_id, ActivityRegistration.activity_id)
            .where(col(ActivityRegistration.activity_id).in_(activity_ids))
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
        )
        per_student: dict[int, list[int]] = {}
        for student_id, activity_id in (await session.exec(stmt)).all():
            per_student.setdefault(student_id, []).append(activity_id)
        return per_student

    @staticmethod
    def parse_id_list(raw: str) -> list[int]:
        """Parse '1,2,3' into [1, 2, 3] (used for the comma-separated query param)."""
        try:
            ids = [int(part) for part in raw.split(",") if part.strip()]
        except ValueError:
            raise ValidationError("source_activity_ids must be comma-separated integers")
        if not ids:
            raise ValidationError("Provide at least one activity id")
        ids = list(dict.fromkeys(ids))
        if len(ids) > MAX_SOURCE_ACTIVITIES:
            raise ValidationError(
                f"At most {MAX_SOURCE_ACTIVITIES} source activities are allowed"
            )
        return ids

    # =========================================================================
    # CANDIDATES PREVIEW
    # =========================================================================

    @staticmethod
    async def get_candidates(
        session: AsyncSession, org_id: int, source_activity_ids: list[int]
    ) -> BlockCandidatesResponse:
        """Preview: students registered in the selected activities (REGISTERED only)."""
        await BlockService._validate_activities_belong_to_org(session, org_id, source_activity_ids)

        per_student = await BlockService._registered_by_activity(session, source_activity_ids)
        infos = await BlockService._load_student_infos(session, list(per_student))
        active = await BlockService._fetch_active_entries(
            session, org_id, datetime.now(timezone.utc)
        )

        candidates = [
            BlockCandidateInfoResponse(
                **infos[student_id].model_dump(),
                registered_activity_ids=sorted(activity_ids),
                already_blocked=student_id in active,
            )
            for student_id, activity_ids in per_student.items()
            if student_id in infos
        ]
        candidates.sort(key=lambda c: c.name.lower())
        return BlockCandidatesResponse(
            source_activity_ids=sorted(source_activity_ids),
            candidates=candidates,
            total=len(candidates),
        )

    # =========================================================================
    # CREATE
    # =========================================================================

    @staticmethod
    async def create_blocks(
        session: AsyncSession,
        redis_client: redis.Redis,
        org_id: int,
        blocker_student_id: int,
        blocker_user_id: str,
        request: BlockCreateRequest,
    ) -> BlockCreateResponse:
        """
        Create one block batch (one reason) for many students.

        - Targets = explicit student_ids + REGISTERED students of source activities,
          minus exclude_student_ids, de-duplicated.
        - A student can have only ONE active block per org: already-blocked students
          are skipped and reported back.
        """
        now = datetime.now(timezone.utc)
        expires_at = ensure_timezone_aware(request.expires_at)
        if expires_at is not None and expires_at <= now:
            raise ValidationError("expires_at must be in the future")

        explicit_ids = list(dict.fromkeys(request.student_ids))
        if blocker_student_id in explicit_ids:
            raise ValidationError("You cannot block yourself")

        source_ids = sorted(set(request.source_activity_ids))
        derived_ids: list[int] = []
        if source_ids:
            await BlockService._validate_activities_belong_to_org(session, org_id, source_ids)
            derived_ids = list(
                (await BlockService._registered_by_activity(session, source_ids)).keys()
            )

        excluded = set(request.exclude_student_ids) | {blocker_student_id}
        target_ids = [
            sid for sid in dict.fromkeys(explicit_ids + derived_ids) if sid not in excluded
        ]
        if not target_ids:
            raise ValidationError("No students left to block after exclusions")

        infos = await BlockService._load_student_infos(session, target_ids)
        missing = [sid for sid in target_ids if sid not in infos]
        if missing:
            raise NotFoundError(f"Students not found: {', '.join(map(str, missing))}")

        # Close out anything that already ended but the sweeper has not tidied yet,
        # so it cannot collide with the one-ACTIVE-block-per-student unique index.
        await BlockService._expire_due_time_blocks(session, now, org_id=org_id)
        await BlockService._apply_count_expiry(session, now, org_id=org_id)

        already_blocked_ids = set(
            (
                await session.exec(
                    select(StudentBlock.student_id)
                    .where(StudentBlock.organization_id == org_id)
                    .where(StudentBlock.status == BlockStatus.ACTIVE)
                    .where(col(StudentBlock.student_id).in_(target_ids))
                )
            ).all()
        )
        to_block = [sid for sid in target_ids if sid not in already_blocked_ids]
        if not to_block:
            raise ConflictError("All selected students are already blocked")

        batch = BlockBatch(
            organization_id=org_id,
            reason=request.reason,
            expires_at=expires_at,
            max_activities=request.max_activities,
            source_activity_ids=source_ids,
            created_by=blocker_user_id,
        )
        session.add(batch)
        await session.flush()
        assert batch.id is not None, "Batch must have an ID after flush"
        batch_id = batch.id

        session.add_all(
            [
                StudentBlock(batch_id=batch_id, organization_id=org_id, student_id=sid)
                for sid in to_block
            ]
        )
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise ConflictError(
                "Some students were blocked by another request at the same time. Please retry."
            )

        await BlockService._rewarm_safely(session, redis_client, org_id)

        return BlockCreateResponse(
            batch_id=batch_id,
            blocked=[infos[sid] for sid in to_block],
            skipped_already_blocked=[infos[sid] for sid in target_ids if sid in already_blocked_ids],
        )

    # =========================================================================
    # LIST
    # =========================================================================

    @staticmethod
    async def list_active_blocks(session: AsyncSession, org_id: int) -> ActiveBlocksResponse:
        """Active blocks of the org, grouped by batch (newest batch first)."""
        now = datetime.now(timezone.utc)
        stmt = (
            select(StudentBlock, BlockBatch, Student, User.name)
            .join(BlockBatch, col(BlockBatch.id) == col(StudentBlock.batch_id))
            .join(Student, col(Student.id) == col(StudentBlock.student_id))
            .join(User, col(User.id) == col(Student.user_id))
            .where(StudentBlock.organization_id == org_id)
            .where(StudentBlock.status == BlockStatus.ACTIVE)
            .where(_not_time_expired(now))
            .order_by(col(BlockBatch.created_at).desc(), col(BlockBatch.id).desc(), col(User.name))
        )
        rows = (await session.exec(stmt)).all()

        batch_ids = list({batch.id for _, batch, _, _ in rows if batch.id is not None})
        serves: dict[int, int] = {}
        if batch_ids:
            serve_rows = await session.exec(
                select(BlockBatchActivityServe.batch_id, func.count())
                .where(col(BlockBatchActivityServe.batch_id).in_(batch_ids))
                .group_by(col(BlockBatchActivityServe.batch_id))
            )
            serves = {batch_id: count for batch_id, count in serve_rows.all()}

        grouped: dict[int, BlockBatchInfoResponse] = {}
        for block, batch, student, name in rows:
            assert batch.id is not None and student.id is not None and block.id is not None
            if batch.id not in grouped:
                grouped[batch.id] = BlockBatchInfoResponse(
                    batch_id=batch.id,
                    reason=batch.reason,
                    expires_at=ensure_timezone_aware(batch.expires_at),
                    max_activities=batch.max_activities,
                    activities_served=serves.get(batch.id, 0),
                    source_activity_ids=batch.source_activity_ids or [],
                    created_by=batch.created_by,
                    created_at=ensure_timezone_aware(batch.created_at),  # type: ignore[arg-type]
                    students=[],
                )
            grouped[batch.id].students.append(
                ActiveBlockInfoResponse(
                    block_id=block.id,
                    blocked_at=ensure_timezone_aware(block.created_at),  # type: ignore[arg-type]
                    student_id=student.id,
                    university_id=student.student_id,
                    name=name,
                    department=student.department.value,
                    year=student.year,
                )
            )

        return ActiveBlocksResponse(
            batches=list(grouped.values()),
            total_students=len(rows),
        )

    # =========================================================================
    # UNBLOCK
    # =========================================================================

    @staticmethod
    async def unblock_batch(
        session: AsyncSession,
        redis_client: redis.Redis,
        org_id: int,
        batch_id: int,
        lifted_by_user_id: str,
        student_ids: Optional[list[int]] = None,
    ) -> UnblockResponse:
        """Lift a whole batch (student_ids omitted) or only the selected students of it."""
        batch = await session.get(BlockBatch, batch_id)
        if not batch or batch.organization_id != org_id:
            raise NotFoundError("Block batch not found")

        stmt = (
            update(StudentBlock)
            .where(col(StudentBlock.batch_id) == batch_id)
            .where(col(StudentBlock.organization_id) == org_id)
            .where(col(StudentBlock.status) == BlockStatus.ACTIVE)
        )
        if student_ids:
            stmt = stmt.where(col(StudentBlock.student_id).in_(student_ids))
        stmt = (
            stmt.values(
                status=BlockStatus.LIFTED,
                lifted_by=lifted_by_user_id,
                lifted_at=datetime.now(timezone.utc),
            )
            .returning(StudentBlock.student_id)
            .execution_options(synchronize_session=False)
        )
        lifted = sorted((await session.execute(stmt)).scalars().all())
        await session.commit()

        if lifted:
            await BlockService._rewarm_safely(session, redis_client, org_id)
        return UnblockResponse(batch_id=batch_id, lifted_student_ids=lifted, lifted_count=len(lifted))

    @staticmethod
    async def unblock_students(
        session: AsyncSession,
        redis_client: redis.Redis,
        org_id: int,
        student_ids: list[int],
        lifted_by_user_id: str,
    ) -> UnblockResponse:
        """Lift the selected students' active blocks, whatever batch they belong to."""
        stmt = (
            update(StudentBlock)
            .where(col(StudentBlock.organization_id) == org_id)
            .where(col(StudentBlock.status) == BlockStatus.ACTIVE)
            .where(col(StudentBlock.student_id).in_(student_ids))
            .values(
                status=BlockStatus.LIFTED,
                lifted_by=lifted_by_user_id,
                lifted_at=datetime.now(timezone.utc),
            )
            .returning(StudentBlock.student_id)
            .execution_options(synchronize_session=False)
        )
        lifted = sorted((await session.execute(stmt)).scalars().all())
        await session.commit()

        if lifted:
            await BlockService._rewarm_safely(session, redis_client, org_id)
        return UnblockResponse(lifted_student_ids=lifted, lifted_count=len(lifted))

    # =========================================================================
    # EXPIRY (housekeeping + count rule)
    # =========================================================================

    @staticmethod
    async def _expire_due_time_blocks(
        session: AsyncSession, now: datetime, org_id: Optional[int] = None
    ) -> set[int]:
        """ACTIVE -> EXPIRED where the batch's expires_at has passed. Returns affected org ids."""
        due_batches = select(BlockBatch.id).where(
            col(BlockBatch.expires_at).is_not(None),
            col(BlockBatch.expires_at) <= now,
        )
        stmt = (
            update(StudentBlock)
            .where(col(StudentBlock.status) == BlockStatus.ACTIVE)
            .where(col(StudentBlock.batch_id).in_(due_batches))
        )
        if org_id is not None:
            stmt = stmt.where(col(StudentBlock.organization_id) == org_id)
        stmt = (
            stmt.values(status=BlockStatus.EXPIRED)
            .returning(StudentBlock.organization_id)
            .execution_options(synchronize_session=False)
        )
        return set((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def _apply_count_expiry(
        session: AsyncSession, now: datetime, org_id: Optional[int] = None
    ) -> set[int]:
        """
        Count rule: a batch with `max_activities` is served by org activities whose
        registration closed after the batch was created, EXCLUDING the batch's own
        source activities (the student is already in those, so they never
        protect a future activity). Once it has been served
        `max_activities` times, its ACTIVE rows become EXPIRED.

        Idempotent: derives the closed activities from the DB every time and
        inserts serve rows with ON CONFLICT DO NOTHING, so duplicate or missed
        scheduler runs (multiple workers, restarts) all converge to the same state.
        Returns affected org ids.
        """
        has_active_rows = (
            exists()
            .where(col(StudentBlock.batch_id) == col(BlockBatch.id))
            .where(col(StudentBlock.status) == BlockStatus.ACTIVE)
        )
        batch_stmt = (
            select(BlockBatch)
            .where(col(BlockBatch.max_activities).is_not(None))
            .where(has_active_rows)
        )
        if org_id is not None:
            batch_stmt = batch_stmt.where(BlockBatch.organization_id == org_id)
        batches = (await session.exec(batch_stmt)).all()

        changed_orgs: set[int] = set()
        for batch in batches:
            assert batch.id is not None and batch.max_activities is not None
            served = set(
                (
                    await session.exec(
                        select(BlockBatchActivityServe.activity_id).where(
                            BlockBatchActivityServe.batch_id == batch.id
                        )
                    )
                ).all()
            )

            slots_left = batch.max_activities - len(served)
            if slots_left > 0:
                closed_stmt = (
                    select(Activity.id)
                    .where(Activity.org_id == batch.organization_id)
                    .where(col(Activity.status).in_(COUNTABLE_ACTIVITY_STATUSES))
                    .where(col(Activity.registration_close).is_not(None))
                    .where(col(Activity.registration_close) <= now)
                    .where(col(Activity.registration_close) > batch.created_at)
                    .order_by(col(Activity.registration_close), col(Activity.id))
                    .limit(slots_left)
                )
                excluded_activity_ids = served | set(batch.source_activity_ids or [])
                if excluded_activity_ids:
                    closed_stmt = closed_stmt.where(
                        col(Activity.id).not_in(list(excluded_activity_ids))
                    )
                new_ids = list((await session.exec(closed_stmt)).all())
                if new_ids:
                    await session.execute(
                        pg_insert(BlockBatchActivityServe)
                        .values([{"batch_id": batch.id, "activity_id": aid} for aid in new_ids])
                        .on_conflict_do_nothing()
                    )
                    served.update(new_ids)

            if len(served) >= batch.max_activities:
                result = await session.execute(
                    update(StudentBlock)
                    .where(col(StudentBlock.batch_id) == batch.id)
                    .where(col(StudentBlock.status) == BlockStatus.ACTIVE)
                    .values(status=BlockStatus.EXPIRED)
                    .returning(StudentBlock.organization_id)
                    .execution_options(synchronize_session=False)
                )
                if result.scalars().all():
                    changed_orgs.add(batch.organization_id)

        return changed_orgs

    @staticmethod
    async def sweep(session: AsyncSession, org_id: Optional[int] = None) -> set[int]:
        """
        Expire everything that is due (time + count), commit, and return the
        org ids whose Redis hash needs a rebuild.
        """
        now = datetime.now(timezone.utc)
        changed = await BlockService._expire_due_time_blocks(session, now, org_id=org_id)
        changed |= await BlockService._apply_count_expiry(session, now, org_id=org_id)
        await session.commit()
        return changed

    @staticmethod
    def _app_redis() -> Optional[redis.Redis]:
        """The app-wide Redis client (None if the app has not started it)."""
        from app.main import r  # Avoid circular import

        return r

    @staticmethod
    async def run_sweep(org_id: Optional[int] = None) -> int:
        """
        Entry point for background jobs (interval sweeper, registration-close job,
        startup catch-up). Safe to run any number of times, from any worker.
        Returns the number of orgs whose blocks changed.
        """
        async with async_session_maker() as session:
            changed = await BlockService.sweep(session, org_id=org_id)

            redis_client = BlockService._app_redis()
            if redis_client is not None:
                for changed_org_id in changed:
                    await BlockService._rewarm_safely(session, redis_client, changed_org_id)

        if changed:
            logger.info("Block sweep updated orgs: %s", sorted(changed))
        return len(changed)

    @staticmethod
    async def consume_activity(activity_id: int) -> int:
        """
        Job run at an activity's registration_close: counts the closed activity
        toward the org's count-limited blocks. Idempotent (see _apply_count_expiry).
        """
        async with async_session_maker() as session:
            org_id = (
                await session.exec(select(Activity.org_id).where(Activity.id == activity_id))
            ).first()
        if org_id is None:
            return 0
        return await BlockService.run_sweep(org_id=org_id)
