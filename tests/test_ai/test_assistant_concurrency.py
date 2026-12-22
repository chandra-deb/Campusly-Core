"""Deterministic real-PostgreSQL concurrency tests for assistant enablement and group deletion.

Uses an isolated PostgreSQL schema with genuine independent asyncpg connections
(NullPool + real COMMITs), asyncio synchronization primitives, and zero time.sleep calls.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError
from app.messaging.engine_client import EngineMember
from app.models.enums import Department, OrgRole, UserType
from app.models.messaging import MessagingGroup
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services.ai_assistant_service import AIAssistantService
from app.services.messaging_service import MessagingService
from tests.migrations import migrate

WAIT_TIMEOUT = 5.0


class _InMemoryAIClient:
    """Minimal async AI Engine double tracking registered groups."""

    def __init__(self) -> None:
        self.groups: dict[str, dict[str, Any]] = {}
        self.delete_calls: list[str] = []

    async def register_group(
        self,
        *,
        group_id: str,
        org_id: str,
        conversation_id: str,
        agent_sub: str,
        agent_joined_seq: int = 0,
        mode: str = "auto",
        actor_id: Optional[str] = None,
    ) -> None:
        self.groups[group_id] = {
            "org_id": org_id,
            "conversation_id": conversation_id,
            "agent_sub": agent_sub,
            "agent_joined_seq": agent_joined_seq,
            "mode": mode,
        }

    async def delete_group(
        self,
        *,
        group_id: str,
        actor_id: Optional[str] = None,
    ) -> None:
        self.delete_calls.append(group_id)
        self.groups.pop(group_id, None)


class _RivalEnableEngineDouble:
    """Barrier-synchronized Messaging double forcing two enable_assistant calls into Tx 1 together."""

    def __init__(
        self,
        *,
        barrier: asyncio.Barrier,
        initial_members: list[EngineMember],
        last_seq: int = 10,
    ) -> None:
        self._barrier = barrier
        self._members: dict[str, EngineMember] = {m.principal: m for m in initial_members}
        self._last_seq = last_seq
        self.add_agent_calls: list[str] = []

    async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
        await asyncio.wait_for(self._barrier.wait(), timeout=WAIT_TIMEOUT)
        return list(self._members.values())

    async def add_agent_member(self, conversation_id: str, agent_sub: str) -> None:
        self.add_agent_calls.append(agent_sub)
        principal = f"agent:{agent_sub}"
        self._members[principal] = EngineMember(
            principal=principal,
            kind="agent",
            sub=agent_sub,
            role="member",
            joined_at="2026-12-22T12:00:00Z",
        )

    async def remove_agent_member(self, conversation_id: str, agent_sub: str) -> int:
        self._members.pop(f"agent:{agent_sub}", None)
        return 204

    async def get_agent_last_seq(self, conversation_id: str, agent_sub: str) -> int:
        return self._last_seq


class _DeleteVsEnableEngineDouble:
    """Deterministically pauses delete_group right after its unlocked read so enable_assistant commits first."""

    def __init__(
        self,
        *,
        initial_members: list[EngineMember],
        delete_in_members_read: asyncio.Event,
        enable_finished: asyncio.Event,
    ) -> None:
        self._members: dict[str, EngineMember] = {m.principal: m for m in initial_members}
        self._delete_in_members_read = delete_in_members_read
        self._enable_finished = enable_finished
        self._paused_once = False

    async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
        if not self._paused_once:
            self._paused_once = True
            self._delete_in_members_read.set()
            await asyncio.wait_for(self._enable_finished.wait(), timeout=WAIT_TIMEOUT)
        return list(self._members.values())

    async def add_agent_member(self, conversation_id: str, agent_sub: str) -> None:
        principal = f"agent:{agent_sub}"
        self._members[principal] = EngineMember(
            principal=principal,
            kind="agent",
            sub=agent_sub,
            role="member",
            joined_at="2026-12-22T12:00:00Z",
        )

    async def get_agent_last_seq(self, conversation_id: str, agent_sub: str) -> int:
        return 7

    async def delete_group(self, conversation_id: str) -> int:
        self._members.clear()
        return 204


async def _seed_president(
    session: AsyncSession, *, name: str, org_name: str
) -> tuple[User, Organization]:
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"{uid[:8]}@nuist.edu.cn",
        password_hash="x",
        name=name,
        user_type=UserType.STUDENT,
        is_active=True,
    )
    org = Organization(name=org_name, is_active=True)
    session.add_all([user, org])
    await session.flush()
    assert org.id is not None
    student = Student(
        user_id=uid,
        student_id=f"S{uid[:8]}",
        department=Department.CST,
        year=2,
    )
    session.add(student)
    await session.flush()
    assert student.id is not None
    session.add(
        OrganizationRole(
            student_id=student.id,
            org_id=org.id,
            role=OrgRole.PRESIDENT,
            is_active=True,
        )
    )
    await session.flush()
    return user, org


async def test_concurrent_rival_enable_and_delete_vs_enable_race(postgres_url):
    schema = f"ai_race_{uuid.uuid4().hex}"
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
        cid1 = uuid.uuid4()
        gid1 = uuid.uuid4()
        cid2 = uuid.uuid4()
        gid2 = uuid.uuid4()

        async with maker() as s:
            p1, org1 = await _seed_president(s, name="Pres Alpha", org_name="Rival Alpha")
            p2, org2 = await _seed_president(s, name="Pres Beta", org_name="Rival Beta")
            assert org1.id is not None and org2.id is not None
            s.add_all(
                [
                    MessagingGroup(
                        id=gid1,
                        conversation_id=cid1,
                        creator_user_id=p1.id,
                        client_key="rival-enable-1",
                        engine_client_key=f"grp-{gid1.hex}",
                        name="Shared Casual Room",
                        description="",
                        provision_body={},
                        status="active",
                        created_at=now,
                        updated_at=now,
                    ),
                    MessagingGroup(
                        id=gid2,
                        conversation_id=cid2,
                        creator_user_id=p1.id,
                        client_key="delete-race-2",
                        engine_client_key=f"grp-{gid2.hex}",
                        name="Delete Race Room",
                        description="",
                        provision_body={},
                        status="active",
                        created_at=now,
                        updated_at=now,
                    ),
                ]
            )
            await s.commit()

        # --- Case 1: Rival-org concurrent enable_assistant on the same casual group ---
        ai_double = _InMemoryAIClient()
        barrier = asyncio.Barrier(2)
        rival_engine = _RivalEnableEngineDouble(
            barrier=barrier,
            initial_members=[
                EngineMember(f"human:{p1.id}", "human", p1.id, "manager", now.isoformat()),
                EngineMember(f"human:{p2.id}", "human", p2.id, "manager", now.isoformat()),
            ],
            last_seq=17,
        )
        svc = AIAssistantService(
            engine_client=rival_engine,  # type: ignore[arg-type]
            ai_client=ai_double,  # type: ignore[arg-type]
            session_maker=maker,
        )

        results = await asyncio.gather(
            svc.enable_assistant(
                caller=p1, conversation_id=str(cid1), org_id=org1.id, activity_ids=[]
            ),
            svc.enable_assistant(
                caller=p2, conversation_id=str(cid1), org_id=org2.id, activity_ids=[]
            ),
            return_exceptions=True,
        )
        successes = [r for r in results if not isinstance(r, BaseException)]
        conflicts = [r for r in results if isinstance(r, ConflictError)]
        assert len(successes) == 1 and len(conflicts) == 1, f"Unexpected race outcomes: {results!r}"
        assert len(rival_engine.add_agent_calls) == 1
        assert ai_double.groups[str(gid1)]["agent_joined_seq"] == 17

        # --- Case 2: delete_group's unlocked read sees assistant_enabled=False, then
        #             enable_assistant commits assistant_enabled=True before delete_group locks FOR UPDATE ---
        delete_in_members_read = asyncio.Event()
        enable_finished = asyncio.Event()
        delete_engine = _DeleteVsEnableEngineDouble(
            initial_members=[
                EngineMember(f"human:{p1.id}", "human", p1.id, "manager", now.isoformat()),
            ],
            delete_in_members_read=delete_in_members_read,
            enable_finished=enable_finished,
        )
        # Separate helper engine for enable_assistant (no pause) sharing the same AI client
        enable_engine = _RivalEnableEngineDouble(
            barrier=asyncio.Barrier(1),
            initial_members=[
                EngineMember(f"human:{p1.id}", "human", p1.id, "manager", now.isoformat()),
            ],
            last_seq=7,
        )
        msg_svc = MessagingService(
            engine_client=delete_engine,  # type: ignore[arg-type]
            ai_client=ai_double,  # type: ignore[arg-type]
            session_maker=maker,
        )
        ai_svc2 = AIAssistantService(
            engine_client=enable_engine,  # type: ignore[arg-type]
            ai_client=ai_double,  # type: ignore[arg-type]
            session_maker=maker,
        )

        del_task = asyncio.create_task(
            msg_svc.delete_group(caller=p1, conversation_id=str(cid2))
        )
        await asyncio.wait_for(delete_in_members_read.wait(), timeout=WAIT_TIMEOUT)

        # Now delete_group already passed its initial unlocked read (assistant_enabled=False).
        # Complete enable_assistant in full, registering gid2 in AI Engine!
        en_resp = await ai_svc2.enable_assistant(
            caller=p1, conversation_id=str(cid2), org_id=org1.id, activity_ids=[]
        )
        assert en_resp.assistant_synced is True
        assert str(gid2) in ai_double.groups

        # Release delete_group into Tx 1 FOR UPDATE -> must detect assistant_enabled=True and delete AI group!
        enable_finished.set()
        await asyncio.wait_for(del_task, timeout=WAIT_TIMEOUT)

        assert str(gid2) not in ai_double.groups
        assert str(gid2) in ai_double.delete_calls
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()
