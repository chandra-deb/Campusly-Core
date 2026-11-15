"""Q1 committed HTTP races on separate physical PostgreSQL connections."""

import asyncio
from dataclasses import dataclass
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.enums import Department, UserType
from app.models.student import Student
from app.models.user import User
from tests.database import temporary_postgres
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func
from sqlmodel import select
from app.api.dependencies.core import get_session
from app.core.config import settings
from app.core.security import create_access_token
from app.models.writing import Post, PostLike, PostRead, Comment, AdminAuditLog


@dataclass(frozen=True)
class CommittedActor:
    user_id: str
    student_id: int | None
    name: str
    email: str
    roll_number: str | None


@pytest.fixture(scope="module")
def writing_committed_url():
    """Own a separate disposable DB, dropped after all sessions are closed.

    Do not reuse postgres_url/test_engine: committed facts must not contaminate
    tests that rely on the suite's outer-transaction rollback isolation.
    """
    try:
        with temporary_postgres() as url:
            yield url
    except RuntimeError as exc:
        raise pytest.UsageError(str(exc)) from None


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def writing_session_factory(writing_committed_url):
    # Each session checks out a separate physical connection. Server-side
    # timeouts bound broken lock-order tests, including during teardown.
    engine = create_async_engine(
        writing_committed_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {"lock_timeout": "5000", "statement_timeout": "15000"},
        },
    )
    try:
        from app import models  # noqa: F401

        async with engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def committed_actors(writing_session_factory):
    """Real identities committed before any competing transaction starts.

    Return scalars, never attached ORM relationships. Seed data remains only in
    this fixture's disposable DB until temporary_postgres drops the entire DB.
    Tests using this fixture must not also request db_session/student_user/client.
    """
    actors = {}
    async with writing_session_factory() as seed:
        for label in ("author", "peer", "admin", "president", "inactive"):
            nonce = uuid.uuid4().hex
            user = User(
                id=str(uuid.uuid4()),
                email=f"q1-{nonce}@example.test",
                password_hash="not-used-by-bearer-token-tests",
                name=f"Q1 {label} {nonce}",
                user_type=UserType.ADMIN if label == "admin" else UserType.STUDENT,
                is_active=label != "inactive",
            )
            seed.add(user)
            await seed.flush()
            student = None
            if label != "admin":
                student = Student(
                    user_id=user.id,
                    student_id=f"Q1-{nonce}",
                    department=Department.CST,
                    year=2,
                    phone="+8801700000000",
                )
                seed.add(student)
                await seed.flush()
                assert student.id is not None
            actors[label] = CommittedActor(
                user_id=user.id,
                student_id=student.id if student else None,
                name=user.name,
                email=str(user.email),
                roll_number=student.student_id if student else None,
            )
        from app.models.organization import Organization
        from app.models.organization_role import OrganizationRole
        from app.models.enums import OrgRole
        org = Organization(name=f"Q1-{uuid.uuid4().hex}", created_by=actors["admin"].user_id)
        seed.add(org)
        await seed.flush()
        seed.add(OrganizationRole(student_id=actors["president"].student_id,
                                  org_id=org.id, role=OrgRole.PRESIDENT))
        await seed.commit()
    return actors


async def test_committed_seed_is_visible_on_independent_connections(
    writing_session_factory, committed_actors,
):
    """Harness only: prove separate PostgreSQL backends see committed seeds."""
    author = committed_actors["author"]

    async def observe(session):
        connection = await session.connection()
        pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        user = await session.get(User, author.user_id)
        student = await session.get(Student, author.student_id)
        assert user is not None and user.name == author.name
        assert student is not None and student.user_id == author.user_id
        return pid

    async with writing_session_factory() as first, writing_session_factory() as second:
        async with asyncio.timeout(20):
            pids = await asyncio.gather(observe(first), observe(second))
        assert pids[0] != pids[1]


def auth(actor):
    return {"Authorization": f"Bearer {create_access_token({'sub': actor.user_id})}"}


@pytest_asyncio.fixture
async def writing_client(writing_session_factory, monkeypatch):
    """Registered main app and real auth; no lifespan/production connections."""
    from app.main import app
    old_overrides = dict(app.dependency_overrides)
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)

    async def session_override():
        async with writing_session_factory() as session:
            yield session

    try:
        app.dependency_overrides[get_session] = session_override
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://q1.test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old_overrides)


async def draft(client, actor, *, anonymous=False):
    response = await client.post("/api/posts", headers=auth(actor), json={
        "body": "Substantial plain text. " * 30,
        "is_anonymous": anonymous,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def published(client, actor, *, anonymous=False):
    post = await draft(client, actor, anonymous=anonymous)
    response = await client.post(f"/api/posts/{post['id']}/publish", headers=auth(actor),
                                json={"expected_version": post["version"]})
    assert response.status_code == 200, response.text
    return response.json()


async def race(*operations):
    gate = asyncio.Event()

    async def contender(operation):
        await gate.wait()
        return await operation

    tasks = [asyncio.create_task(contender(operation)) for operation in operations]
    gate.set()
    async with asyncio.timeout(20):
        return await asyncio.gather(*tasks)


@pytest.mark.parametrize("same_row", [False, True])
async def test_publication_http_race(writing_client, writing_session_factory, committed_actors, same_row):
    author = committed_actors["author"]
    first = await draft(writing_client, author)
    second = first if same_row else await draft(writing_client, author, anonymous=True)
    responses = await race(*(
        writing_client.post(f"/api/posts/{post['id']}/publish", headers=auth(author),
                            json={"expected_version": post["version"]})
        for post in (first, second)))
    assert sorted(r.status_code for r in responses) == ([200, 200] if same_row else [200, 409])
    if not same_row:
        assert next(r for r in responses if r.status_code == 409).json()["details"]["code"] == "DAILY_POST_LIMIT_REACHED"
    async with writing_session_factory() as verify:
        rows = (await verify.exec(select(Post).where(Post.student_id == author.student_id))).all()
        winners = [p for p in rows if p.status == "PUBLISHED"]
        assert len(winners) == 1
        winner = winners[0]
        assert winner.version == 2 and winner.published_date == winner.published_at.date()
        assert len([p for p in rows if p.status == "DRAFT"]) == (0 if same_row else 1)
    retry = await writing_client.post(f"/api/posts/{winner.id}/publish", headers=auth(author), json={"expected_version": 1})
    assert retry.status_code == 200 and retry.json()["published_at"] == next(r.json()["published_at"] for r in responses if r.status_code == 200)


async def test_mixed_like_read_http_races(writing_client, writing_session_factory, committed_actors):
    a = committed_actors
    post = await published(writing_client, a["author"])
    base = f"/api/posts/{post['id']}"
    responses = await race(*[
        writing_client.post(base + suffix, headers=auth(a[label]), json={})
        for suffix, label in [("/likes", "peer")] * 4 + [("/likes", "president")] +
        [("/reads", "peer")] * 4 + [("/reads", "author"), ("/reads", "admin")]
    ])
    assert all(r.status_code == 200 for r in responses)
    assert sum(r.json().get("counted", False) for r in responses) == 1
    # Unlike/re-like contend on the same fact; final response alone is not truth.
    responses = await race(*[
        writing_client.request(method, base + "/likes", headers=auth(a["peer"]), **({"json": {}} if method == "POST" else {}))
        for method in ("DELETE", "POST", "DELETE", "POST")
    ])
    assert all(r.status_code == 200 for r in responses)
    async with writing_session_factory() as verify:
        row = await verify.get(Post, post["id"])
        likes = (await verify.exec(select(PostLike).where(PostLike.post_id == row.id))).all()
        reads = (await verify.exec(select(PostRead).where(PostRead.post_id == row.id))).all()
        assert row.like_count == len(likes) in (1, 2)
        assert row.read_count == len(reads) == 1
        assert reads[0].reader_id == a["peer"].user_id


@pytest.mark.parametrize("interaction", ["likes", "reads", "comments"])
@pytest.mark.parametrize("transition", ["hide", "delete"])
async def test_parent_transition_vs_interaction(writing_client, writing_session_factory, committed_actors, interaction, transition):
    a = committed_actors
    post = await published(writing_client, a["author"])
    base = f"/api/posts/{post['id']}"
    mutation = (writing_client.post(f"/api/admin/posts/{post['id']}/hide", headers=auth(a["admin"]), json={"reason": "Q1 moderation reason"})
                if transition == "hide" else writing_client.delete(base, headers=auth(a["author"])))
    changed, interacted = await race(mutation, writing_client.post(base + "/" + interaction,
        headers=auth(a["peer"]), json={"body": "Reader's substantial discussion. " * 3} if interaction == "comments" else {}))
    assert changed.status_code == (200 if transition == "hide" else 204)
    assert interacted.status_code in (200, 201, 404)
    later = await writing_client.post(base + "/" + interaction, headers=auth(a["peer"]),
        json={"body": "Reader's substantial discussion. " * 3} if interaction == "comments" else {})
    assert later.status_code == 404
    async with writing_session_factory() as verify:
        row = await verify.get(Post, post["id"])
        assert (row.hidden_at is not None) if transition == "hide" else (row.deleted_at is not None)
        for model, counter in ((PostLike, "like_count"), (PostRead, "read_count"), (Comment, "comment_count")):
            facts = (await verify.exec(select(func.count()).select_from(model).where(model.post_id == row.id))).one()
            assert getattr(row, counter) == facts == (int(interacted.status_code != 404) if model == {"likes": PostLike, "reads": PostRead, "comments": Comment}[interaction] else 0)


async def test_independent_comment_flags_and_parent_restore(writing_client, writing_session_factory, committed_actors):
    a = committed_actors
    post = await published(writing_client, a["author"])
    base = f"/api/posts/{post['id']}"
    response = await writing_client.post(base + "/comments", headers=auth(a["peer"]), json={"body": "A thoughtful root comment. " * 4})
    assert response.status_code == 201
    cid = response.json()["id"]
    owner_url = base + f"/comments/{cid}/author-hide"
    admin_url = f"/api/admin/posts/{post['id']}/comments/{cid}"
    reason = {"reason": "Q1 moderation reason"}
    results = await race(writing_client.put(owner_url, headers=auth(a["author"]), json={}),
                         writing_client.post(admin_url + "/hide", headers=auth(a["admin"]), json=reason))
    assert all(r.status_code == 200 and r.json()["comment_count"] == 0 for r in results)
    assert (await writing_client.post(f"/api/admin/posts/{post['id']}/hide", headers=auth(a["admin"]), json=reason)).status_code == 200
    # Admin can clear its comment flag while the parent remains hidden.
    restored = await writing_client.post(admin_url + "/restore", headers=auth(a["admin"]), json=reason)
    assert restored.status_code == 200 and restored.json()["comment_count"] == 0
    assert (await writing_client.post(f"/api/admin/posts/{post['id']}/restore", headers=auth(a["admin"]), json=reason)).status_code == 200
    restored = await writing_client.delete(owner_url, headers=auth(a["author"]))
    assert restored.status_code == 200 and restored.json()["comment_count"] == 1
    async with writing_session_factory() as verify:
        row = await verify.get(Post, post["id"])
        comment = await verify.get(Comment, cid)
        assert row.hidden_at is None and row.comment_count == 1
        assert comment.author_hidden_at is comment.admin_hidden_at is comment.deleted_at is None
        audits = (await verify.exec(select(AdminAuditLog).where(AdminAuditLog.target_type == "COMMENT", AdminAuditLog.target_id == cid))).all()
        assert sorted(r.action for r in audits) == ["HIDE_COMMENT", "RESTORE_COMMENT"]
