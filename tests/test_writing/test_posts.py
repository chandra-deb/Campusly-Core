"""B1 HTTP lifecycle plus committed, independent-session publication races."""
import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from app.api.dependencies.core import get_session
from app.api.endpoints.writing.posts import config_router, router
from app.core.config import settings
from app.core.security import create_access_token
from app.exceptions import ConflictError
from app.models.writing import Post
from app.schemas.writing.posts import CreatePostRequest, UpdatePostRequest
from app.services.writing import posts
# These fixtures own a separate disposable DB; never combine with db_session.
from tests.test_writing.test_concurrency import (  # noqa: F401
    committed_actors, writing_committed_url, writing_session_factory,
)


@pytest_asyncio.fixture
async def b1_client(db_session, monkeypatch):
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.include_router(config_router, prefix="/api")

    async def session_override():
        yield db_session

    app.dependency_overrides[get_session] = session_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def new_draft(client, token, **values):
    response = await client.post("/api/posts", headers=bearer(token), json=values)
    assert response.status_code == 201, response.text
    return response.json()


async def publish(client, token, draft):
    return await client.post(f"/api/posts/{draft['id']}/publish", headers=bearer(token),
                             json={"expected_version": draft["version"]})


async def test_empty_draft_validation_and_normalized_publish(b1_client, student_token, db_session):
    draft = await new_draft(b1_client, student_token)
    assert draft["version"] == 1 and draft["body"] == "" and draft["can_publish"]
    rejected = await publish(b1_client, student_token, draft)
    assert rejected.status_code == 400
    assert rejected.json()["details"]["code"] == "TEXT_TOO_SHORT"
    stored = await db_session.get(Post, draft["id"])
    assert stored.status == "DRAFT" and stored.published_at is None
    response = await b1_client.patch(f"/api/posts/{draft['id']}", headers=bearer(student_token), json={
        "expected_version": 1, "body": "\n" + "文" * 500 + "\r\n",
    })
    assert response.status_code == 200, response.text
    updated = response.json()
    assert "title" not in updated and updated["body"] == "文" * 500
    assert updated["version"] == 2 and updated["edited_at"] is None
    result = await publish(b1_client, student_token, updated)
    assert result.status_code == 200, result.text
    assert result.json()["version"] == 3 and not result.json()["can_publish"]
    assert stored.status == "PUBLISHED" and stored.published_date == stored.published_at.date()


@pytest.mark.parametrize("payload,code", [
    ({"body": "x" * 10001}, "TEXT_TOO_LONG"),
    ({"body": " " * 40001}, "TEXT_TOO_LONG"),
    ({"body": "private\x00text"}, "INVALID_TEXT"),
])
async def test_save_limits_do_not_create_rows(b1_client, student_token, db_session, payload, code):
    response = await b1_client.post("/api/posts", headers=bearer(student_token), json=payload)
    assert response.status_code == 400
    assert response.json()["details"]["code"] == code
    assert (await db_session.exec(select(func.count()).select_from(Post))).one() == 0
    assert "private" not in response.text


async def test_padding_cannot_publish(b1_client, student_token):
    draft = await new_draft(b1_client, student_token, body=("a\n " * 200))
    assert draft["body_char_count"] == 399
    result = await publish(b1_client, student_token, draft)
    assert result.status_code == 400 and result.json()["details"]["code"] == "TEXT_TOO_SHORT"


@pytest.mark.parametrize("payload", [
    {"student_id": 123}, {"like_count": 900}, {"title": None}, {"is_anonymous": 1},
    {"activity_ids": [True]}, {"published_at": "2026-01-01T00:00:00Z"},
])
async def test_unknown_or_mistyped_fields_are_redacted(b1_client, student_token, payload):
    response = await b1_client.post("/api/posts", headers=bearer(student_token), json=payload)
    assert response.status_code == 422
    assert all("input" not in error and "ctx" not in error for error in response.json()["detail"])


async def test_versions_noops_immutable_metadata_and_edit_position(b1_client, student_token, db_session):
    draft = await new_draft(b1_client, student_token, body="a" * 500)
    path = f"/api/posts/{draft['id']}"
    noop = await b1_client.patch(path, headers=bearer(student_token), json={"expected_version": 1, "body": "\n" + "a" * 500 + "\r\n"})
    assert noop.status_code == 200 and noop.json()["version"] == 1
    stale = await b1_client.post(path + "/publish", headers=bearer(student_token), json={"expected_version": 2})
    assert stale.status_code == 409 and stale.json()["details"]["code"] == "STALE_WRITE"
    published = (await publish(b1_client, student_token, draft)).json()
    for field, value in (("is_anonymous", False), ("activity_ids", [])):
        result = await b1_client.patch(path, headers=bearer(student_token), json={"expected_version": 2, field: value})
        assert result.status_code == 409 and result.json()["details"]["code"] == "PUBLISHED_METADATA_IMMUTABLE"
    changed = await b1_client.patch(path, headers=bearer(student_token), json={"expected_version": 2, "body": "b" * 500})
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 3 and changed.json()["edited_at"] is not None
    assert changed.json()["published_at"] == published["published_at"]
    stale = await b1_client.patch(path, headers=bearer(student_token), json={"expected_version": 2, "body": "c" * 500})
    assert stale.status_code == 409
    assert (await db_session.get(Post, draft["id"])).body == "b" * 500
    retry = await publish(b1_client, student_token, draft)
    assert retry.status_code == 200 and retry.json()["version"] == 3


async def test_owner_auth_and_disabled_config(b1_client, student_token, admin_token, monkeypatch, db_session):
    draft = await new_draft(b1_client, student_token)
    for method, path, body in (("get", f"/api/me/posts/{draft['id']}", None),
                               ("patch", f"/api/posts/{draft['id']}", {"expected_version": 1}),
                               ("delete", f"/api/posts/{draft['id']}", None)):
        # Admin has no student profile and cannot enter owner operations.
        result = await b1_client.request(method, path, headers=bearer(admin_token), json=body)
        assert result.status_code == 403
    assert (await b1_client.post("/api/posts", headers=bearer(admin_token), json={})).status_code == 403
    # Preserve the repository's HTTPBearer missing-credentials response.
    assert (await b1_client.get("/api/posts")).status_code == 403
    monkeypatch.setattr(settings, "WRITING_ENABLED", False)
    denied = await b1_client.get("/api/posts", headers=bearer(student_token))
    assert denied.status_code == 503 and denied.json()["details"]["code"] == "WRITING_DISABLED"
    config = await b1_client.get("/api/writing/config", headers=bearer(admin_token))
    assert config.status_code == 200 and config.json()["enabled"] is False
    assert config.headers["cache-control"] == "private, no-store"
    assert (await db_session.get(Post, draft["id"])).status == "DRAFT"


async def test_other_student_private_access_is_404(b1_client, student_token, db_session, student_profile):
    from app.models.user import User
    from app.models.student import Student
    from app.models.enums import UserType, Department

    user = User(id="b1-other", name="Other Student", email="b1-other@example.test", password_hash="unused", user_type=UserType.STUDENT)
    db_session.add(user)
    await db_session.flush()
    db_session.add(Student(user_id=user.id, student_id="B1-OTHER", department=Department.CST, year=1))
    await db_session.flush()
    token = create_access_token({"sub": user.id})
    draft = await new_draft(b1_client, student_token, body="owner private text")
    responses = [
        await b1_client.get(f"/api/me/posts/{draft['id']}", headers=bearer(token)),
        await b1_client.get(f"/api/posts/{draft['id']}", headers=bearer(token)),
        await b1_client.patch(f"/api/posts/{draft['id']}", headers=bearer(token), json={"expected_version": 1, "body": "attack"}),
        await b1_client.delete(f"/api/posts/{draft['id']}", headers=bearer(token)),
        await b1_client.post(f"/api/posts/{draft['id']}/publish", headers=bearer(token), json={"expected_version": 1}),
    ]
    assert all(r.status_code == 404 for r in responses)
    assert len({r.text for r in responses}) == 1
    assert "owner private text" not in responses[0].text
    assert (await db_session.get(Post, draft["id"])).body == "owner private text"


async def test_soft_delete_retains_daily_slot_and_hidden_not_editable(b1_client, student_token, db_session, admin_user):
    draft = await new_draft(b1_client, student_token, body="a" * 500, is_anonymous=True)
    result = await publish(b1_client, student_token, draft)
    assert result.status_code == 200
    post = await db_session.get(Post, draft["id"])
    original_publication = post.published_at
    post.hidden_at = datetime.now(timezone.utc)
    post.hidden_by_admin_id = admin_user.id
    post.hidden_reason = "Reason for moderation"
    await db_session.flush()
    assert (await b1_client.get(f"/api/posts/{post.id}", headers=bearer(student_token))).status_code == 404
    owner = await b1_client.get(f"/api/me/posts/{post.id}", headers=bearer(student_token))
    assert owner.status_code == 200 and owner.json()["hidden_reason"] == "Reason for moderation"
    assert (await publish(b1_client, student_token, draft)).status_code == 409
    assert (await b1_client.patch(f"/api/posts/{post.id}", headers=bearer(student_token), json={"expected_version": 2, "body": "b" * 500})).status_code == 409
    for _ in range(2):
        assert (await b1_client.delete(f"/api/posts/{post.id}", headers=bearer(student_token))).status_code == 204
    assert post.deleted_at is not None and post.published_at == original_publication
    assert (await b1_client.get(f"/api/me/posts/{post.id}", headers=bearer(student_token))).status_code == 404
    state = await b1_client.get("/api/me/writing-state", headers=bearer(student_token))
    assert not state.json()["can_publish"]
    next_time = datetime.fromisoformat(state.json()["next_post_available_at"].replace("Z", "+00:00"))
    assert next_time.hour == next_time.minute == next_time.second == 0
    next_draft = await new_draft(b1_client, student_token, body="b" * 500)
    retry = await publish(b1_client, student_token, next_draft)
    assert retry.status_code == 409 and retry.json()["details"]["code"] == "DAILY_POST_LIMIT_REACHED"


async def test_two_drafts_race_one_daily_slot(writing_session_factory, committed_actors):
    actor = committed_actors["author"]
    async with writing_session_factory() as seed:
        drafts = [await posts.create_post(seed, actor.student_id, CreatePostRequest(
            body="a" * 500, is_anonymous=anonymous)) for anonymous in (False, True)]
    gate = asyncio.Event()

    async def contender(draft):
        async with writing_session_factory() as session:
            await gate.wait()
            try:
                return await posts.publish_post(session, actor.student_id, draft.id, draft.version)
            except ConflictError as exc:
                return exc.details["code"]

    tasks = [asyncio.create_task(contender(draft)) for draft in drafts]
    gate.set()
    async with asyncio.timeout(20):
        results = await asyncio.gather(*tasks)
    assert sum(not isinstance(r, str) for r in results) == 1
    assert [r for r in results if isinstance(r, str)] == ["DAILY_POST_LIMIT_REACHED"]
    async with writing_session_factory() as verify:
        rows = (await verify.exec(select(Post).where(Post.student_id == actor.student_id))).all()
        assert sum(row.status == "PUBLISHED" for row in rows) == 1
        assert sum(row.status == "DRAFT" and row.published_at is None for row in rows) == 1


async def test_same_draft_race_idempotent(writing_session_factory, committed_actors):
    actor = committed_actors["author"]
    async with writing_session_factory() as seed:
        draft = await posts.create_post(seed, actor.student_id, CreatePostRequest(body="a" * 500))
    gate = asyncio.Event()

    async def contender():
        async with writing_session_factory() as session:
            await gate.wait()
            return await posts.publish_post(session, actor.student_id, draft.id, draft.version)

    tasks = [asyncio.create_task(contender()) for _ in range(2)]
    gate.set()
    async with asyncio.timeout(20):
        results = await asyncio.gather(*tasks)
    assert results[0].published_at == results[1].published_at
    assert results[0].version == results[1].version == 2
    async with writing_session_factory() as verify:
        assert (await verify.exec(select(func.count()).select_from(Post).where(
            Post.student_id == actor.student_id, Post.status == "PUBLISHED"))).one() == 1


async def test_http_publication_race_returns_200_and_409(writing_session_factory, committed_actors, monkeypatch):
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    actor = committed_actors["author"]
    app = FastAPI()
    app.include_router(router, prefix="/api")

    async def request_session():
        async with writing_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = request_session
    token = create_access_token({"sub": actor.user_id})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        drafts = [await new_draft(client, token, body="a" * 500,
                                  is_anonymous=anonymous) for anonymous in (False, True)]
        async with asyncio.timeout(20):
            responses = await asyncio.gather(*(publish(client, token, draft) for draft in drafts))
        assert sorted(response.status_code for response in responses) == [200, 409]
        conflict = next(response for response in responses if response.status_code == 409)
        assert conflict.json()["details"]["code"] == "DAILY_POST_LIMIT_REACHED"
        assert "server_now" in conflict.json()["details"]
        assert "next_post_available_at" in conflict.json()["details"]
        assert conflict.headers["cache-control"] == "private, no-store"
    async with writing_session_factory() as verify:
        rows = (await verify.exec(select(Post).where(Post.student_id == actor.student_id))).all()
        assert sum(row.status == "PUBLISHED" for row in rows) == 1
        assert sum(row.status == "DRAFT" and row.version == 1 for row in rows) == 1


async def test_concurrent_patch_prevents_lost_updates(writing_session_factory, committed_actors):
    actor = committed_actors["author"]
    async with writing_session_factory() as seed:
        draft = await posts.create_post(seed, actor.student_id, CreatePostRequest())
    gate = asyncio.Event()

    async def patch(body):
        async with writing_session_factory() as session:
            await gate.wait()
            try:
                return await posts.update_post(session, actor.student_id, draft.id,
                    UpdatePostRequest(expected_version=1, body=body))
            except ConflictError as exc:
                return exc.details["code"]

    tasks = [asyncio.create_task(patch(body)) for body in ("first edit", "second edit")]
    gate.set()
    async with asyncio.timeout(20):
        results = await asyncio.gather(*tasks)
    assert [r for r in results if isinstance(r, str)] == ["STALE_WRITE"]
    winner = next(r for r in results if not isinstance(r, str))
    async with writing_session_factory() as verify:
        row = await verify.get(Post, draft.id)
        assert row.version == 2 and row.body == winner.body


async def test_publication_clock_is_after_row_lock_wait(writing_session_factory, committed_actors):
    actor = committed_actors["author"]
    async with writing_session_factory() as seed:
        draft = await posts.create_post(seed, actor.student_id, CreatePostRequest(body="a" * 500))
    started = asyncio.Event()
    async with writing_session_factory() as blocker:
        await posts.lock_post(blocker, draft.id)

        async def waiting_publisher():
            async with writing_session_factory() as session:
                transaction_start = (await session.exec(select(func.now()))).one()
                started.set()
                result = await posts.publish_post(session, actor.student_id, draft.id, 1)
                return transaction_start, result

        task = asyncio.create_task(waiting_publisher())
        async with asyncio.timeout(20):
            await started.wait()
            released_at = await posts.database_now(blocker)
            await blocker.commit()
            transaction_start, result = await task
    assert transaction_start < released_at <= result.published_at


async def test_unrelated_commit_integrity_failure_rolls_back_without_daily_code(
    writing_session_factory, committed_actors, monkeypatch,
):
    actor = committed_actors["author"]
    async with writing_session_factory() as seed:
        draft = await posts.create_post(seed, actor.student_id, CreatePostRequest(body="a" * 500))
    async with writing_session_factory() as session:
        async def failing_commit():
            raise IntegrityError("secret sql", {"private": "must not echo"}, Exception("unrelated integrity failure"))

        monkeypatch.setattr(session, "commit", failing_commit)
        with pytest.raises(IntegrityError):
            await posts.publish_post(session, actor.student_id, draft.id, 1)
    async with writing_session_factory() as verify:
        row = await verify.get(Post, draft.id)
        assert row.status == "DRAFT" and row.version == 1 and row.published_at is None


async def test_utc_rollover_uses_database_date_not_session_timezone(writing_session_factory, committed_actors):
    from sqlalchemy import text

    actor = committed_actors["author"]
    async with writing_session_factory() as session:
        await session.exec(text("SET TIME ZONE 'Pacific/Honolulu'"))
        now = await posts.database_now(session)
        previous = now - timedelta(days=1)
        old = Post(student_id=actor.student_id, body="a" * 500,
                   status="PUBLISHED", published_at=previous, published_date=previous.date(),
                   deleted_at=now)
        session.add(old)
        await session.commit()
        draft = await posts.create_post(session, actor.student_id, CreatePostRequest(body="a" * 500))
        assert draft.can_publish
        await session.exec(text("SET TIME ZONE 'Pacific/Honolulu'"))
        result = await posts.publish_post(session, actor.student_id, draft.id, draft.version)
        stored = await session.get(Post, draft.id)
        assert stored.published_date == result.published_at.astimezone(timezone.utc).date()
        assert not result.can_publish


def test_only_named_daily_unique_violation_is_classified():
    class DriverError(Exception):
        sqlstate = "23505"
        constraint_name = "some_other_unique_constraint"

    error = DriverError("must not parse text uq_writing_posts_student_day")
    wrapped = IntegrityError("sql", {}, error)
    assert not posts._is_daily_constraint(wrapped)
    error.constraint_name = "uq_writing_posts_student_day"
    assert posts._is_daily_constraint(wrapped)
    error.sqlstate = "23503"
    assert not posts._is_daily_constraint(wrapped)
