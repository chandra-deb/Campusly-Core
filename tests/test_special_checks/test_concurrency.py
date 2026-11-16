"""Window lifecycle and duplicate races on separate PostgreSQL connections."""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, ValidationError
from app.models import SpecialCheck, SpecialCheckWindow, SpecialQrKey
from app.schemas.special_check import ManualSpecialMarkRequest, ScanSpecialQrRequest
from app.services import special_check_service as svc
from app.services.special_check_service import SpecialCheckService as Service
from app.utils.special_qr_token import build_qr_payload, generate_current_token
from tests.database import temporary_postgres
from tests.factories import create_activity, create_registration, create_student


@pytest.fixture(scope="module")
def committed_url():
    # Separate from the suite's rollback-isolated database: these tests commit
    # seed rows so independent physical connections can see them.
    with temporary_postgres() as url:
        yield url


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def sessions(committed_url):
    engine = create_async_engine(committed_url, poolclass=NullPool,
        connect_args={"server_settings": {"lock_timeout": "5000", "statement_timeout": "10000"}})
    try:
        async with engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def actors(sessions):
    async with sessions() as db:
        activity = await create_activity(db)
        student = await create_student(db)
        volunteers = [await create_student(db), await create_student(db)]
        await create_registration(db, activity=activity, student=student)
        await db.commit()
    return activity, student, volunteers


@pytest_asyncio.fixture
async def opened(sessions, actors):
    activity, _, _ = actors
    async with sessions() as db:
        await Service.open_window(db, activity, activity.created_by)
    return actors


async def activate(sessions, actors):
    activity, student, _ = actors
    async with sessions() as db:
        return await Service.activate_student_qr(db, activity, student)


async def operation(db, actors, kind, qr=None, volunteer_index=0):
    activity, student, volunteers = actors
    if kind == "activate":
        return await Service.activate_student_qr(db, activity, student)
    if kind == "manual":
        return await Service.mark_manual(db, activity, volunteers[volunteer_index].id,
            ManualSpecialMarkRequest(student_number=student.student_id))
    token = generate_current_token(qr.secret_key, student.id, activity.id)
    return await Service.scan_qr(db, activity, volunteers[volunteer_index].id,
        ScanSpecialQrRequest(qr_payload=build_qr_payload(student.id, activity.id, token)))


async def wait_until_blocked(sessions, waiter, holder):
    """Observe the real PostgreSQL lock wait instead of relying on a sleep."""
    async with asyncio.timeout(4):
        async with sessions() as observer:
            while True:
                blockers = (await observer.exec(select(func.pg_blocking_pids(waiter)))).one()
                if holder in blockers:
                    return
                await asyncio.sleep(0.01)


@pytest.mark.parametrize("kinds", [("scan", "scan"), ("manual", "manual"), ("scan", "manual")])
async def test_concurrent_marks_return_original_winner(sessions, opened, monkeypatch, kinds):
    qr = await activate(sessions, opened)
    original = svc._get_existing_check
    barrier = asyncio.Barrier(2)

    async def simultaneous_lookup(db, activity_id, student_id):
        existing = await original(db, activity_id, student_id)
        if existing is None:
            await barrier.wait()
        return existing

    monkeypatch.setattr(svc, "_get_existing_check", simultaneous_lookup)

    async def mark(index):
        async with sessions() as db:
            return await operation(db, opened, kinds[index], qr, index)

    async with asyncio.timeout(10):
        results = await asyncio.gather(mark(0), mark(1))
    assert sorted(result.status for result in results) == ["ALREADY_MARKED", "MARKED"]
    assert results[0].marked_at == results[1].marked_at
    assert results[0].method == results[1].method
    assert results[0].marked_by_name == results[1].marked_by_name
    async with sessions() as db:
        checks = (await db.exec(select(SpecialCheck).where(
            SpecialCheck.activity_id == opened[0].id))).all()
        assert len(checks) == 1


@pytest.mark.parametrize("kind", ["activate", "manual", "scan"])
@pytest.mark.parametrize("existing_key", [False, True])
async def test_close_waits_for_inflight_mutation(
    sessions, opened, monkeypatch, kind, existing_key,
):
    qr = await activate(sessions, opened) if existing_key or kind == "scan" else None
    activity, _, _ = opened
    original = svc._require_open_window
    locked = asyncio.Event()
    release = asyncio.Event()
    closing_started = asyncio.Event()
    pids = {}

    async def hold_shared_lock(db, activity_id):
        window = await original(db, activity_id)
        pids["mutation"] = (await db.exec(select(func.pg_backend_pid()))).one()
        locked.set()
        await release.wait()
        return window

    monkeypatch.setattr(svc, "_require_open_window", hold_shared_lock)

    async def mutate():
        async with sessions() as db:
            return await operation(db, opened, kind, qr)

    async def close():
        async with sessions() as db:
            pids["close"] = (await db.exec(select(func.pg_backend_pid()))).one()
            closing_started.set()
            return await Service.close_window(db, activity)

    mutation = asyncio.create_task(mutate())
    closing = None
    try:
        await asyncio.wait_for(locked.wait(), 5)
        closing = asyncio.create_task(close())
        await asyncio.wait_for(closing_started.wait(), 5)
        await wait_until_blocked(sessions, pids["close"], pids["mutation"])
        assert not closing.done()
    finally:
        release.set()
        async with asyncio.timeout(10):
            results = await asyncio.gather(mutation, *([closing] if closing else []))

    if kind == "activate":
        qr = results[0]
    assert results[1].total_marked == (0 if kind == "activate" else 1)
    monkeypatch.setattr(svc, "_require_open_window", original)
    async with sessions() as db:
        keys = (await db.exec(select(SpecialQrKey).where(
            SpecialQrKey.activity_id == activity.id))).all()
        assert all(key.secret_key is None and not key.is_active for key in keys)
        await Service.open_window(db, activity, activity.created_by)
        if qr:
            with pytest.raises(ValidationError, match="Invalid or expired QR"):
                await operation(db, opened, "scan", qr)


@pytest.mark.parametrize("kind", ["activate", "manual", "scan"])
async def test_mutation_waiting_for_close_rechecks_window(sessions, opened, monkeypatch, kind):
    qr = await activate(sessions, opened)
    activity, _, _ = opened
    original = svc._get_open_window
    closing_locked = asyncio.Event()
    release = asyncio.Event()
    mutation_started = asyncio.Event()
    pids = {}

    async def hold_exclusive_lock(db, activity_id, *, lock=None):
        window = await original(db, activity_id, lock=lock)
        if lock == "exclusive":
            pids["close"] = (await db.exec(select(func.pg_backend_pid()))).one()
            closing_locked.set()
            await release.wait()
        return window

    monkeypatch.setattr(svc, "_get_open_window", hold_exclusive_lock)

    async def close():
        async with sessions() as db:
            return await Service.close_window(db, activity)

    async def mutate():
        async with sessions() as db:
            pids["mutation"] = (await db.exec(select(func.pg_backend_pid()))).one()
            mutation_started.set()
            with pytest.raises(ValidationError, match="window is not open"):
                await operation(db, opened, kind, qr)

    closing = asyncio.create_task(close())
    mutation = None
    try:
        await asyncio.wait_for(closing_locked.wait(), 5)
        mutation = asyncio.create_task(mutate())
        await asyncio.wait_for(mutation_started.wait(), 5)
        await wait_until_blocked(sessions, pids["mutation"], pids["close"])
        assert not mutation.done()
    finally:
        release.set()
        async with asyncio.timeout(10):
            await asyncio.gather(closing, *([mutation] if mutation else []))
    async with sessions() as db:
        assert not (await db.exec(select(SpecialCheck).where(
            SpecialCheck.activity_id == activity.id))).all()
        key = (await db.exec(select(SpecialQrKey).where(
            SpecialQrKey.activity_id == activity.id))).one()
        assert key.secret_key is None and not key.is_active


async def test_concurrent_activation_upserts_one_key(sessions, opened, monkeypatch):
    original = svc._require_open_window
    barrier = asyncio.Barrier(2)

    async def simultaneous_activation(db, activity_id):
        window = await original(db, activity_id)
        await barrier.wait()
        return window

    monkeypatch.setattr(svc, "_require_open_window", simultaneous_activation)
    async with asyncio.timeout(10):
        results = await asyncio.gather(activate(sessions, opened), activate(sessions, opened))
    assert results[0].secret_key != results[1].secret_key
    async with sessions() as db:
        keys = (await db.exec(select(SpecialQrKey).where(
            SpecialQrKey.activity_id == opened[0].id))).all()
        assert len(keys) == 1
        assert keys[0].secret_key in {result.secret_key for result in results}
        assert keys[0].is_active


async def test_concurrent_open_returns_conflict(sessions, actors, monkeypatch):
    activity, _, _ = actors
    original = svc._get_open_window
    barrier = asyncio.Barrier(2)

    async def simultaneous_open(db, activity_id):
        window = await original(db, activity_id)
        assert window is None
        await barrier.wait()
        return window

    monkeypatch.setattr(svc, "_get_open_window", simultaneous_open)

    async def open_window():
        async with sessions() as db:
            return await Service.open_window(db, activity, activity.created_by)

    async with asyncio.timeout(10):
        results = await asyncio.gather(open_window(), open_window(), return_exceptions=True)
    assert sum(isinstance(result, ConflictError) for result in results) == 1
    assert sum(not isinstance(result, Exception) for result in results) == 1
    async with sessions() as db:
        windows = (await db.exec(select(SpecialCheckWindow).where(
            SpecialCheckWindow.activity_id == activity.id))).all()
        assert len(windows) == 1 and windows[0].is_open
