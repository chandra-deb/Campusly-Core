"""Deterministic real-PostgreSQL asyncio.Barrier concurrency tests for invite redemption.

Uses an isolated PostgreSQL schema with genuine independent asyncpg connections
(NullPool + real COMMITs), bounded timeouts, and zero time.sleep calls.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError
from app.messaging.engine_client import EngineMember
from app.models.enums import UserType
from app.models.messaging import (
    MessagingGroup,
    MessagingGroupInvite,
    MessagingGroupInviteRedemption,
)
from app.models.user import User
from app.services.messaging_service import MessagingService
from tests.migrations import migrate

WAIT_TIMEOUT = 5.0


class BarrierEngineClient:
    """Deterministic barrier-synchronized Engine double for concurrency tests.

    Holds both redeemers at `list_all_members_as_service` so they race into Step 1's
    PostgreSQL row locks simultaneously, and optionally holds the winner inside
    `add_member` until the caller signals release so the loser deterministically
    observes the in-flight reservation and `pg_stat_activity` can be asserted with
    zero other active transactions.
    """

    def __init__(
        self,
        *,
        barrier: asyncio.Barrier,
        initial_members: list[EngineMember],
        admin_engine,
        hold_add_member: bool = False,
    ) -> None:
        self._barrier = barrier
        self._members: dict[str, EngineMember] = {m.principal: m for m in initial_members}
        self._admin_engine = admin_engine
        self._hold_add_member = hold_add_member
        self.winner_in_add_member = asyncio.Event()
        self.release_winner = asyncio.Event()
        self.add_member_calls: list[str] = []
        self.idle_in_tx_at_barrier: int = -1
        self.idle_in_tx_during_add_member: int = -1

    async def _count_idle_in_tx(self) -> int:
        async with self._admin_engine.connect() as conn:
            val = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND state = 'idle in transaction' "
                        "AND pid <> pg_backend_pid()"
                    )
                )
            ).scalar_one()
            return int(val)

    async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
        snapshot = list(self._members.values())
        # Both tasks are parked outside any DB transaction right at the barrier;
        # check pg_stat_activity only once both are inside this HTTP call.
        party_idx = await asyncio.wait_for(self._barrier.wait(), timeout=WAIT_TIMEOUT)
        if party_idx == 0:
            self.idle_in_tx_at_barrier = await self._count_idle_in_tx()
        await asyncio.wait_for(self._barrier.wait(), timeout=WAIT_TIMEOUT)
        return snapshot

    async def add_member(self, conversation_id: str, user_id: str) -> None:
        self.add_member_calls.append(user_id)
        if self._hold_add_member:
            self.winner_in_add_member.set()
            await asyncio.wait_for(self.release_winner.wait(), timeout=WAIT_TIMEOUT)
            # Loser has already finished and committed/rolled back; check zero idle-in-tx.
            self.idle_in_tx_during_add_member = await self._count_idle_in_tx()
        principal = f"human:{user_id}"
        self._members[principal] = EngineMember(
            principal=principal,
            kind="human",
            sub=user_id,
            role="member",
            joined_at="2026-12-15T12:00:00.000000Z",
        )


async def test_concurrent_redeemers_max_uses_one_strictly_one_wins(postgres_url):
    schema = f"msg_race_{uuid.uuid4().hex}"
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

        now = datetime.now(timezone.utc)
        cid = uuid.uuid4()
        gid = uuid.uuid4()
        inv_id = uuid.uuid4()
        code = "23456789ABCD"

        async with maker() as seed_session:
            manager = User(
                id=str(uuid.uuid4()),
                email="mgr@race.test",
                password_hash="unused",
                name="Race Manager",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            user_a = User(
                id=str(uuid.uuid4()),
                email="a@race.test",
                password_hash="unused",
                name="Redeemer A",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            user_b = User(
                id=str(uuid.uuid4()),
                email="b@race.test",
                password_hash="unused",
                name="Redeemer B",
                user_type=UserType.STUDENT,
                is_active=True,
            )
            seed_session.add_all([manager, user_a, user_b])
            await seed_session.flush()

            seed_session.add(
                MessagingGroup(
                    id=gid,
                    conversation_id=cid,
                    creator_user_id=manager.id,
                    client_key="race-group-1",
                    engine_client_key=f"grp-{gid.hex}",
                    name="Race Group",
                    description="Concurrency test",
                    provision_body={"kind": "group"},
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            await seed_session.flush()
            seed_session.add(
                MessagingGroupInvite(
                    id=inv_id,
                    group_id=gid,
                    code=code,
                    created_by_user_id=manager.id,
                    max_uses=1,
                    consumed_count=0,
                    reserved_count=0,
                    revoked_at=None,
                    created_at=now,
                )
            )
            await seed_session.commit()

        # 1. Two distinct users race on max_uses=1 (winner held until loser returns)
        barrier = asyncio.Barrier(2)
        engine_double = BarrierEngineClient(
            barrier=barrier,
            admin_engine=admin_engine,
            hold_add_member=True,
            initial_members=[
                EngineMember(
                    principal=f"human:{manager.id}",
                    kind="human",
                    sub=manager.id,
                    role="manager",
                    joined_at="2026-12-15T12:00:00.000000Z",
                )
            ],
        )

        loser_done = asyncio.Event()

        async def _redeem(user: User):
            svc = MessagingService(engine_client=engine_double, session_maker=maker)  # type: ignore[arg-type]
            try:
                return await svc.redeem_invite(caller=user, raw_code=code)
            except Exception as exc:
                loser_done.set()
                return exc

        task_a = asyncio.create_task(_redeem(user_a))
        task_b = asyncio.create_task(_redeem(user_b))
        await asyncio.wait_for(engine_double.winner_in_add_member.wait(), timeout=WAIT_TIMEOUT)
        await asyncio.wait_for(loser_done.wait(), timeout=WAIT_TIMEOUT)
        engine_double.release_winner.set()
        results = await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=WAIT_TIMEOUT)

        successes = [r for r in results if not isinstance(r, Exception)]
        conflicts = [r for r in results if isinstance(r, ConflictError)]
        assert len(successes) == 1, f"Expected strictly 1 winner, got {results}"
        assert len(conflicts) == 1, f"Expected strictly 1 ConflictError, got {results}"
        assert successes[0].conversation_id == str(cid)
        assert successes[0].already_member is False
        assert len(engine_double.add_member_calls) == 1
        assert engine_double.idle_in_tx_at_barrier == 0
        assert engine_double.idle_in_tx_during_add_member == 0

        async with maker() as verify_session:
            inv_after = await verify_session.get(MessagingGroupInvite, inv_id)
            assert inv_after is not None
            assert inv_after.consumed_count == 1
            assert inv_after.reserved_count == 0
            redemptions = (
                await verify_session.exec(
                    select(MessagingGroupInviteRedemption).where(
                        MessagingGroupInviteRedemption.invite_id == inv_id
                    )
                )
            ).all()
            assert len(redemptions) == 1
            assert redemptions[0].state == "redeemed"
            assert redemptions[0].redemption_count == 1

        # 2. Same user racing two concurrent redeems while winner is held in add_member
        inv2_id = uuid.uuid4()
        code2 = "3456789ABCDE"
        async with maker() as s2:
            inv1 = await s2.get(MessagingGroupInvite, inv_id)
            assert inv1 is not None
            inv1.revoked_at = now
            s2.add(inv1)
            await s2.flush()
            s2.add(
                MessagingGroupInvite(
                    id=inv2_id,
                    group_id=gid,
                    code=code2,
                    created_by_user_id=manager.id,
                    max_uses=5,
                    consumed_count=0,
                    reserved_count=0,
                    revoked_at=None,
                    created_at=now,
                )
            )
            await s2.commit()

        same_user_barrier = asyncio.Barrier(2)
        engine_double2 = BarrierEngineClient(
            barrier=same_user_barrier,
            admin_engine=admin_engine,
            hold_add_member=True,
            initial_members=[
                EngineMember(
                    principal=f"human:{manager.id}",
                    kind="human",
                    sub=manager.id,
                    role="manager",
                    joined_at="2026-12-15T12:00:00.000000Z",
                )
            ],
        )
        same_loser_done = asyncio.Event()

        async def _redeem_same():
            svc = MessagingService(engine_client=engine_double2, session_maker=maker)  # type: ignore[arg-type]
            try:
                return await svc.redeem_invite(caller=user_b, raw_code=code2)
            except Exception as exc:
                same_loser_done.set()
                return exc

        t1 = asyncio.create_task(_redeem_same())
        t2 = asyncio.create_task(_redeem_same())
        await asyncio.wait_for(engine_double2.winner_in_add_member.wait(), timeout=WAIT_TIMEOUT)
        await asyncio.wait_for(same_loser_done.wait(), timeout=WAIT_TIMEOUT)
        engine_double2.release_winner.set()
        same_results = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=WAIT_TIMEOUT)

        assert sum(not isinstance(r, Exception) for r in same_results) == 1
        assert sum(isinstance(r, ConflictError) for r in same_results) == 1
        assert len(engine_double2.add_member_calls) == 1
        assert engine_double2.idle_in_tx_at_barrier == 0
        assert engine_double2.idle_in_tx_during_add_member == 0

        async with maker() as verify_session2:
            inv2_after = await verify_session2.get(MessagingGroupInvite, inv2_id)
            assert inv2_after is not None
            assert inv2_after.consumed_count == 1
            assert inv2_after.reserved_count == 0

        # 3. Same user stale-snapshot race: Request B takes snapshot BEFORE Request A finishes,
        # then enters Step 1 AFTER Request A has finalized -> idempotent already_member=True, consumed_count stays 1!
        inv3_id = uuid.uuid4()
        code3 = "456789ABCDEF"
        async with maker() as s3:
            inv2_cur = await s3.get(MessagingGroupInvite, inv2_id)
            assert inv2_cur is not None
            inv2_cur.revoked_at = now
            s3.add(inv2_cur)
            await s3.flush()
            s3.add(
                MessagingGroupInvite(
                    id=inv3_id,
                    group_id=gid,
                    code=code3,
                    created_by_user_id=manager.id,
                    max_uses=5,
                    consumed_count=0,
                    reserved_count=0,
                    revoked_at=None,
                    created_at=now,
                )
            )
            await s3.commit()

        b_snapshot_taken = asyncio.Event()
        a_finished = asyncio.Event()

        class StaleSnapshotSameUserEngine:
            def __init__(self) -> None:
                self.calls = 0
                self.add_calls = 0

            async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
                self.calls += 1
                snap = [
                    EngineMember(
                        principal=f"human:{manager.id}",
                        kind="human",
                        sub=manager.id,
                        role="manager",
                        joined_at="2026-12-15T12:00:00.000000Z",
                    )
                ]
                if self.calls == 1:
                    # Request B captures stale snapshot, signals A, then waits until A commits Step 3.
                    b_snapshot_taken.set()
                    await asyncio.wait_for(a_finished.wait(), timeout=WAIT_TIMEOUT)
                return snap

            async def add_member(self, conversation_id: str, user_id: str) -> None:
                self.add_calls += 1

        stale_engine = StaleSnapshotSameUserEngine()

        async def _req_b():
            svc = MessagingService(engine_client=stale_engine, session_maker=maker)  # type: ignore[arg-type]
            return await svc.redeem_invite(caller=user_a, raw_code=code3)

        async def _req_a():
            await asyncio.wait_for(b_snapshot_taken.wait(), timeout=WAIT_TIMEOUT)
            svc = MessagingService(engine_client=stale_engine, session_maker=maker)  # type: ignore[arg-type]
            res = await svc.redeem_invite(caller=user_a, raw_code=code3)
            a_finished.set()
            return res

        res_b, res_a = await asyncio.wait_for(asyncio.gather(_req_b(), _req_a()), timeout=WAIT_TIMEOUT)
        assert res_a.already_member is False
        assert res_b.already_member is True
        assert stale_engine.add_calls == 1
        async with maker() as verify_s3:
            inv3_after = await verify_s3.get(MessagingGroupInvite, inv3_id)
            assert inv3_after is not None
            assert inv3_after.consumed_count == 1
            assert inv3_after.reserved_count == 0

        # 4. Stale-snapshot lease reconciliation guard: a snapshot captured BEFORE a lease expires
        # MUST NOT release that lease after it expires later (prevents max_uses=1 over-admission!).
        inv4_id = uuid.uuid4()
        code4 = "56789ABCDEFG"
        async with maker() as s4:
            inv3_cur = await s4.get(MessagingGroupInvite, inv3_id)
            assert inv3_cur is not None
            inv3_cur.revoked_at = now
            s4.add(inv3_cur)
            await s4.flush()
            db_now = (await s4.execute(text("SELECT statement_timestamp()"))).scalar_one()
            s4.add(
                MessagingGroupInvite(
                    id=inv4_id,
                    group_id=gid,
                    code=code4,
                    created_by_user_id=manager.id,
                    max_uses=1,
                    consumed_count=0,
                    reserved_count=1,
                    revoked_at=None,
                    created_at=db_now,
                )
            )
            await s4.flush()
            # Lease expires in the future relative to snapshot_at (will be mutated to expired mid-flight)
            s4.add(
                MessagingGroupInviteRedemption(
                    invite_id=inv4_id,
                    user_id=user_a.id,
                    state="reserved",
                    redemption_count=0,
                    lease_token=uuid.uuid4(),
                    lease_expires_at=db_now + timedelta(seconds=60),
                    created_at=db_now,
                    redeemed_at=None,
                )
            )
            await s4.commit()

        class StaleLeaseCheckEngine:
            async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
                # Simulate lease expiring AFTER Step 0a captured snapshot_at, BEFORE Step 0d runs:
                # snapshot_at < lease_expires_at < Step 0d statement_timestamp().
                async with maker() as s_exp:
                    exp_ts = (await s_exp.execute(text("SELECT statement_timestamp()"))).scalar_one()
                    red = await s_exp.get(MessagingGroupInviteRedemption, (inv4_id, user_a.id))
                    assert red is not None
                    red.lease_expires_at = exp_ts
                    s_exp.add(red)
                    await s_exp.commit()
                return [
                    EngineMember(
                        principal=f"human:{manager.id}",
                        kind="human",
                        sub=manager.id,
                        role="manager",
                        joined_at="2026-12-15T12:00:00.000000Z",
                    )
                ]

            async def add_member(self, conversation_id: str, user_id: str) -> None:
                raise AssertionError("Should never admit second user when max_uses=1 lease was live at snapshot_at")

        svc4 = MessagingService(engine_client=StaleLeaseCheckEngine(), session_maker=maker)  # type: ignore[arg-type]
        with pytest.raises(ConflictError):
            await svc4.redeem_invite(caller=user_b, raw_code=code4)

        # 5. Stale lease_token fencing: mismatched lease_token cannot finalize or release active lease
        async with maker() as s_fence:
            red_a = await s_fence.get(MessagingGroupInviteRedemption, (inv4_id, user_a.id))
            assert red_a is not None
            real_token = red_a.lease_token
            assert real_token is not None
        wrong_token = uuid.uuid4()
        assert wrong_token != real_token
        await svc4._finalize_reservation_fenced(
            group_id=gid, invite_id=inv4_id, user_id=user_a.id, lease_token=wrong_token
        )
        await svc4._release_reservation_fenced(
            group_id=gid, invite_id=inv4_id, user_id=user_a.id, lease_token=wrong_token
        )
        async with maker() as verify_fence:
            inv4_after = await verify_fence.get(MessagingGroupInvite, inv4_id)
            red4_after = await verify_fence.get(MessagingGroupInviteRedemption, (inv4_id, user_a.id))
            assert inv4_after is not None and inv4_after.reserved_count == 1 and inv4_after.consumed_count == 0
            assert red4_after is not None and red4_after.state == "reserved" and red4_after.lease_token == real_token

        # 6. Invite revoked WHILE Step 2 Engine HTTP is in flight -> Step 3 still finalizes cleanly!
        inv5_id = uuid.uuid4()
        code5 = "6789ABCDEFGH"
        async with maker() as s5:
            inv4_cur = await s5.get(MessagingGroupInvite, inv4_id)
            assert inv4_cur is not None
            inv4_cur.revoked_at = now
            s5.add(inv4_cur)
            await s5.flush()
            s5.add(
                MessagingGroupInvite(
                    id=inv5_id,
                    group_id=gid,
                    code=code5,
                    created_by_user_id=manager.id,
                    max_uses=2,
                    consumed_count=0,
                    reserved_count=0,
                    revoked_at=None,
                    created_at=now,
                )
            )
            await s5.commit()

        class RevokeMidFlightEngine:
            async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
                return [
                    EngineMember(
                        principal=f"human:{manager.id}",
                        kind="human",
                        sub=manager.id,
                        role="manager",
                        joined_at="2026-12-15T12:00:00.000000Z",
                    )
                ]

            async def add_member(self, conversation_id: str, user_id: str) -> None:
                async with maker() as revoke_s:
                    inv5_cur = await revoke_s.get(MessagingGroupInvite, inv5_id)
                    assert inv5_cur is not None
                    inv5_cur.revoked_at = datetime.now(timezone.utc)
                    revoke_s.add(inv5_cur)
                    await revoke_s.commit()

        svc5 = MessagingService(engine_client=RevokeMidFlightEngine(), session_maker=maker)  # type: ignore[arg-type]
        res5 = await svc5.redeem_invite(caller=user_a, raw_code=code5)
        assert res5.conversation_id == str(cid)
        assert res5.already_member is False

        async with maker() as verify_session5:
            inv5_after = await verify_session5.get(MessagingGroupInvite, inv5_id)
            assert inv5_after is not None
            assert inv5_after.revoked_at is not None
            assert inv5_after.consumed_count == 1
            assert inv5_after.reserved_count == 0

        # 7. Concurrent invite rotations serialize cleanly via messaging_groups FOR UPDATE
        class RotationEngine:
            async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
                return [
                    EngineMember(
                        principal=f"human:{manager.id}",
                        kind="human",
                        sub=manager.id,
                        role="manager",
                        joined_at="2026-12-15T12:00:00.000000Z",
                    )
                ]

        rot_svc = MessagingService(engine_client=RotationEngine(), session_maker=maker)  # type: ignore[arg-type]
        rot_results = await asyncio.wait_for(
            asyncio.gather(
                rot_svc.create_or_rotate_invite(caller=manager, conversation_id=str(cid), max_uses=3),
                rot_svc.create_or_rotate_invite(caller=manager, conversation_id=str(cid), max_uses=4),
            ),
            timeout=WAIT_TIMEOUT,
        )
        assert len(rot_results) == 2
        assert rot_results[0].code != rot_results[1].code
        async with maker() as verify_rot:
            active_invs = (
                await verify_rot.exec(
                    select(MessagingGroupInvite).where(
                        MessagingGroupInvite.group_id == gid,
                        MessagingGroupInvite.revoked_at.is_(None),
                    )
                )
            ).all()
            assert len(active_invs) == 1
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()
