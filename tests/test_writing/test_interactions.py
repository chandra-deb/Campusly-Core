"""B2 HTTP contracts and real PostgreSQL interaction facts (T13/T15)."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.endpoints.writing.comments import router
from app.core.config import settings
from app.core.security import create_access_token
from app.models.enums import Department, UserType
from app.models.student import Student
from app.models.user import User
from app.models.writing import Comment, Post, PostLike, PostRead
from app.services.writing.interactions import record_read, set_like


async def seed(session):
    """Unique rows can also be committed for cross-connection concurrency tests."""
    actors = []
    for name in ("Writer", "Reader", "Other"):
        key = uuid.uuid4().hex
        user = User(id=key, email=f"{key}@example.test", name=name,
                    password_hash="unused", user_type=UserType.STUDENT, is_active=True)
        session.add(user)
        await session.flush()
        student = Student(user_id=key, student_id=key[:16], department=Department.CST, year=2)
        session.add(student)
        await session.flush()
        actors.append((key, student.id))
    now = datetime.now(timezone.utc)
    post = Post(student_id=actors[0][1], body="A" * 500,
                status="PUBLISHED", published_at=now, published_date=now.date())
    session.add(post)
    await session.flush()
    return post, actors


def auth(user_id):
    return {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}


@pytest_asyncio.fixture
async def discussion_client(db_session, monkeypatch):
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    app = FastAPI()
    app.include_router(router, prefix="/api")

    async def session_override():
        yield db_session

    app.dependency_overrides[get_session] = session_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_like_read_idempotence_and_database_facts(db_session, discussion_client, admin_user):
    post, actors = await seed(db_session)
    post_id = post.id
    url = f"/api/posts/{post_id}"
    for _ in range(2):
        result = await discussion_client.post(url + "/likes", json={}, headers=auth(actors[1][0]))
        assert result.status_code == 200
        assert result.json() == {"post_id": post_id, "has_liked": True, "like_count": 1}
        assert result.headers["cache-control"] == "private, no-store"
    assert (await db_session.exec(select(func.count()).select_from(PostLike))).one() == 1
    for _ in range(2):
        result = await discussion_client.delete(url + "/likes", headers=auth(actors[1][0]))
        assert result.json() == {"post_id": post_id, "has_liked": False, "like_count": 0}
    for user_id, expected in ((actors[0][0], False), (admin_user.id, False),
                              (actors[1][0], True), (actors[1][0], False)):
        result = await discussion_client.post(url + "/reads", json={}, headers=auth(user_id))
        assert result.status_code == 200
        assert result.json()["counted"] is expected
    await db_session.refresh(post)
    assert (post.like_count, post.read_count) == (0, 1)
    assert (await db_session.exec(select(func.count()).select_from(PostRead))).one() == 1
    assert (await db_session.exec(select(func.count()).select_from(PostLike))).one() == 0


@pytest.mark.asyncio
async def test_interaction_roles_validation_and_invisible_parent(db_session, discussion_client, admin_user):
    post, actors = await seed(db_session)
    url = f"/api/posts/{post.id}"
    assert (await discussion_client.post(url + "/likes", json={}, headers=auth(admin_user.id))).status_code == 403
    assert (await discussion_client.post(url + "/likes", json={"student_id": 2}, headers=auth(actors[1][0]))).status_code == 422
    assert (await discussion_client.post(url + "/reads", json={"reader_id": "spoof"}, headers=auth(actors[1][0]))).status_code == 422
    post.deleted_at = datetime.now(timezone.utc)
    await db_session.flush()
    for suffix in ("likes", "reads"):
        response = await discussion_client.post(url + "/" + suffix, json={}, headers=auth(actors[1][0]))
        assert response.status_code == 404
        assert response.json()["details"]["code"] == "RESOURCE_NOT_FOUND"
    assert (await db_session.exec(select(func.count()).select_from(PostLike))).one() == 0
    assert (await db_session.exec(select(func.count()).select_from(PostRead))).one() == 0


@pytest.mark.asyncio
async def test_independent_session_duplicate_facts_and_arithmetic(test_engine):
    async with AsyncSession(test_engine, expire_on_commit=False) as seed_session:
        post, actors = await seed(seed_session)
        post_id = post.id
        await seed_session.commit()
    start = asyncio.Event()

    async def like(student_id, liked=True):
        async with AsyncSession(test_engine, expire_on_commit=False) as session:
            await start.wait()
            return await set_like(session, post_id, student_id, liked=liked)

    async def read(user_id, student_id):
        async with AsyncSession(test_engine, expire_on_commit=False) as session:
            await start.wait()
            return await record_read(session, post_id, user_id, student_id=student_id)

    try:
        tasks = [asyncio.create_task(like(actors[1][1])) for _ in range(4)]
        tasks += [asyncio.create_task(like(actors[2][1]))]
        tasks += [asyncio.create_task(read(*actors[1])) for _ in range(4)]
        start.set()
        responses = await asyncio.wait_for(asyncio.gather(*tasks), timeout=15)
        assert sum(r.counted for r in responses if hasattr(r, "counted")) == 1
        async with AsyncSession(test_engine) as session:
            post = await session.get(Post, post_id)
            assert (post.like_count, post.read_count) == (2, 1)
            assert (await session.exec(select(func.count()).select_from(PostLike).where(PostLike.post_id == post_id))).one() == 2
            assert (await session.exec(select(func.count()).select_from(PostRead).where(PostRead.post_id == post_id))).one() == 1
        await asyncio.wait_for(asyncio.gather(*(like(actors[1][1], False) for _ in range(4))), timeout=15)
        async with AsyncSession(test_engine) as session:
            assert (await session.get(Post, post_id)).like_count == 1
            assert (await session.exec(select(func.count()).select_from(PostLike).where(PostLike.post_id == post_id))).one() == 1
    finally:
        async with AsyncSession(test_engine) as session:
            for table in (Comment, PostLike, PostRead):
                await session.exec(delete(table).where(table.post_id == post_id))
            await session.exec(delete(Post).where(Post.id == post_id))
            await session.exec(delete(Student).where(Student.id.in_([a[1] for a in actors])))
            await session.exec(delete(User).where(User.id.in_([a[0] for a in actors])))
            await session.commit()


@pytest.mark.asyncio
async def test_failed_like_commit_rolls_back_fact_and_counter(db_session, discussion_client, monkeypatch):
    post, actors = await seed(db_session)
    post_id = post.id
    await db_session.commit()

    async def fail_commit():
        raise RuntimeError("Injected failure")

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "commit", fail_commit)
        response = await discussion_client.post(f"/api/posts/{post_id}/likes", json={}, headers=auth(actors[1][0]))
    assert response.status_code == 500
    assert response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    await db_session.rollback()
    assert (await db_session.exec(select(func.count()).select_from(PostLike).where(PostLike.post_id == post_id))).one() == 0
    assert (await db_session.get(Post, post_id)).like_count == 0
