"""T14/T16 discussion lifecycle, privacy, counters, and cursor contracts."""
import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError
from app.models.student import Student
from app.models.user import User
from app.models.writing import Comment, Post, PostLike, PostRead
from app.schemas.writing.comments import CreateCommentRequest
from app.services.writing.comments import create_comment
from app.services.writing.policy import apply_comment_visibility_delta, comment_is_visible, lock_post
from tests.test_writing.test_interactions import auth, discussion_client, seed  # noqa: F401

BODY = "A thoughtful comment with enough substance to satisfy the minimum length."


async def create(client, post_id, user_id, parent_id=None, body=BODY):
    return await client.post(f"/api/posts/{post_id}/comments", headers=auth(user_id),
                             json={"body": body, "parent_id": parent_id})


@pytest.mark.asyncio
async def test_tombstones_existing_replies_and_terminal_deletion(db_session, discussion_client):
    post, actors = await seed(db_session)
    owner, reader, other = actors
    base = f"/api/posts/{post.id}/comments"
    root = await create(discussion_client, post.id, reader[0])
    assert root.status_code == 201
    root_id = root.json()["id"]
    reply = await create(discussion_client, post.id, other[0], root_id)
    assert reply.status_code == 201
    assert (await create(discussion_client, post.id, reader[0], reply.json()["id"])).json()["details"]["code"] == "REPLY_DEPTH_EXCEEDED"
    assert (await discussion_client.delete(f"{base}/{root_id}", headers=auth(other[0]))).status_code == 404
    for _ in range(2):
        response = await discussion_client.delete(f"{base}/{root_id}", headers=auth(reader[0]))
        assert response.status_code == 204 and response.content == b""
    page = (await discussion_client.get(base, headers=auth(owner[0]))).json()
    tombstone = page["items"][0]
    assert tombstone["id"] == root_id and tombstone["reply_count"] == 1
    assert tombstone["body"] is None and tombstone["author"] is None
    assert tombstone["author_label"] == "UNAVAILABLE" and tombstone["unavailable"] is True
    assert tombstone["is_post_author"] is False
    assert not any(tombstone["viewer"].values())
    replies = await discussion_client.get(f"{base}/{root_id}/replies", headers=auth(reader[0]))
    assert [c["id"] for c in replies.json()["items"]] == [reply.json()["id"]]
    response = await create(discussion_client, post.id, reader[0], root_id)
    assert response.status_code == 409 and response.json()["details"]["code"] == "COMMENT_UNAVAILABLE"
    await db_session.refresh(post)
    assert post.comment_count == 1
    assert (await db_session.exec(select(func.count()).select_from(Comment))).one() == 2
    await discussion_client.delete(f"{base}/{reply.json()['id']}", headers=auth(other[0]))
    assert (await discussion_client.get(base, headers=auth(owner[0]))).json()["items"] == []
    assert (await discussion_client.get(f"{base}/{root_id}/replies", headers=auth(owner[0]))).status_code == 404
    await db_session.refresh(post)
    assert post.comment_count == 0


@pytest.mark.asyncio
async def test_empty_cursor_rejected_on_all_discussion_lists(db_session, discussion_client):
    post, actors = await seed(db_session)
    owner, reader, _ = actors
    root = (await create(discussion_client, post.id, reader[0])).json()["id"]
    hidden = (await create(discussion_client, post.id, reader[0])).json()["id"]
    response = await discussion_client.put(
        f"/api/posts/{post.id}/comments/{hidden}/author-hide", json={}, headers=auth(owner[0]))
    assert response.status_code == 200
    urls = (
        f"/api/posts/{post.id}/comments",
        f"/api/posts/{post.id}/comments/{root}/replies",
        f"/api/me/posts/{post.id}/hidden-comments",
    )
    for url in urls:
        # The parent is visible, the reply parent is a valid root, and the
        # private list caller owns the post: only cursor validation can fail.
        assert (await discussion_client.get(url, headers=auth(owner[0]))).status_code == 200
        response = await discussion_client.get(url, params={"cursor": ""}, headers=auth(owner[0]))
        assert response.status_code == 400
        assert response.json()["details"]["code"] == "INVALID_CURSOR"


@pytest.mark.asyncio
async def test_author_hiding_private_list_and_independent_admin_flag(db_session, discussion_client, admin_user):
    post, actors = await seed(db_session)
    owner, reader, _ = actors
    comment_id = (await create(discussion_client, post.id, reader[0])).json()["id"]
    base = f"/api/posts/{post.id}/comments/{comment_id}/author-hide"
    hidden_url = f"/api/me/posts/{post.id}/hidden-comments"
    assert (await discussion_client.put(base, json={}, headers=auth(reader[0]))).status_code == 404
    for _ in range(2):
        response = await discussion_client.put(base, json={}, headers=auth(owner[0]))
        assert response.json() == {"comment_id": comment_id, "author_hidden": True, "comment_count": 0}
    hidden = (await discussion_client.get(hidden_url, headers=auth(owner[0]))).json()["items"][0]
    assert hidden["body"] == BODY and hidden["author_hidden_at"]
    assert hidden["viewer"]["can_restore"] is True
    assert (await discussion_client.get(hidden_url, headers=auth(reader[0]))).status_code == 404
    assert (await discussion_client.get(hidden_url, headers=auth(admin_user.id))).status_code == 403
    comment = await db_session.get(Comment, comment_id)
    before = comment_is_visible(comment)
    comment.admin_hidden_at = datetime.now(timezone.utc)
    comment.admin_hidden_by = admin_user.id
    comment.admin_hidden_reason = "Administrative reason"
    await db_session.flush()
    await apply_comment_visibility_delta(db_session, post, before=before, after=comment_is_visible(comment))
    assert (await discussion_client.get(hidden_url, headers=auth(owner[0]))).json()["items"] == []
    restored = await discussion_client.delete(base, headers=auth(owner[0]))
    assert restored.json()["comment_count"] == 0
    await db_session.refresh(comment)
    assert comment.author_hidden_at is None and comment.admin_hidden_at is not None
    before = comment_is_visible(comment)
    comment.admin_hidden_at = comment.admin_hidden_by = comment.admin_hidden_reason = None
    await db_session.flush()
    await apply_comment_visibility_delta(db_session, post, before=before, after=comment_is_visible(comment))
    await db_session.refresh(post)
    assert post.comment_count == 1


@pytest.mark.asyncio
async def test_anonymous_author_masked_in_creation_lists_and_private_hidden_list(db_session, discussion_client, admin_user):
    post, actors = await seed(db_session)
    owner, reader, _ = actors
    post.is_anonymous = True
    await db_session.flush()
    rejected = await create(discussion_client, post.id, owner[0])
    assert rejected.status_code == 400
    assert rejected.json()["details"]["code"] == "ANONYMOUS_AUTHOR_REPLY_ONLY"
    root_id = (await create(discussion_client, post.id, reader[0])).json()["id"]
    reply = await create(discussion_client, post.id, owner[0], root_id)
    assert reply.status_code == 201
    reply_id = reply.json()["id"]
    for value in (reply.json(), (await discussion_client.get(
        f"/api/posts/{post.id}/comments/{root_id}/replies", headers=auth(admin_user.id))).json()["items"][0]):
        assert value["author"] is None and value["author_label"] == "AUTHOR"
        assert value["is_post_author"] is True
        assert owner[0] not in str(value)
    await discussion_client.put(f"/api/posts/{post.id}/comments/{reply_id}/author-hide", json={}, headers=auth(owner[0]))
    value = (await discussion_client.get(f"/api/me/posts/{post.id}/hidden-comments", headers=auth(owner[0]))).json()["items"][0]
    assert value["author"] is None and value["author_label"] == "AUTHOR"
    await db_session.refresh(post)
    assert post.comment_count == 1


@pytest.mark.asyncio
async def test_validation_pagination_and_parent_first_privacy(db_session, discussion_client, admin_user):
    post, actors = await seed(db_session)
    owner, reader, _ = actors
    base = f"/api/posts/{post.id}/comments"
    assert (await create(discussion_client, post.id, admin_user.id)).status_code == 403
    for body, status in ((" x " * 2, 400), ("x" * 2001, 400), ("x" * 8001, 400), ("x\x00" * 30, 400)):
        assert (await create(discussion_client, post.id, reader[0], body=body)).status_code == status
    assert (await discussion_client.post(base, headers=auth(reader[0]), json={"body": BODY, "student_id": 3})).status_code == 422
    ids = [(await create(discussion_client, post.id, reader[0])).json()["id"] for _ in range(3)]
    # Equal timestamps exercise the ID tie-break rather than timestamp-only paging.
    rows = (await db_session.exec(select(Comment).where(Comment.id.in_(ids)))).all()
    for row in rows:
        row.created_at = rows[0].created_at
    await db_session.flush()
    first = (await discussion_client.get(base, params={"limit": 2}, headers=auth(reader[0]))).json()
    assert [c["id"] for c in first["items"]] == ids[:2] and first["has_more"]
    last = (await discussion_client.get(base, params={"limit": 2, "cursor": first["next_cursor"]}, headers=auth(reader[0]))).json()
    assert [c["id"] for c in last["items"]] == ids[2:]
    assert last["next_cursor"] is None and not last["has_more"]
    assert (await discussion_client.get(base, params={"cursor": "garbage"}, headers=auth(reader[0]))).status_code == 400
    assert (await discussion_client.get(base, params={"limit": 51}, headers=auth(reader[0]))).status_code == 422
    foreign = Post(student_id=reader[1])
    db_session.add(foreign)
    await db_session.flush()
    child = Comment(post_id=foreign.id, student_id=reader[1], body=BODY)
    db_session.add(child)
    await db_session.flush()
    assert (await create(discussion_client, post.id, owner[0], child.id)).status_code == 404
    post.deleted_at = datetime.now(timezone.utc)
    await db_session.flush()
    for child_id in (ids[0], child.id, 9999999):
        response = await discussion_client.get(f"{base}/{child_id}/replies", headers=auth(reader[0]))
        assert response.status_code == 404 and response.json()["details"]["code"] == "RESOURCE_NOT_FOUND"
    assert (await create(discussion_client, post.id, reader[0])).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["root", "post"])
async def test_waiting_reply_reloads_stale_post_and_parent_after_lock(test_engine, target):
    """Prove a real PostgreSQL lock wait, not merely concurrent coroutine scheduling."""
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        post, actors = await seed(session)
        root = Comment(post_id=post.id, student_id=actors[1][1], body=BODY)
        session.add(root)
        post.comment_count = 1
        await session.flush()
        post_id, root_id = post.id, root.id
        await session.commit()
    try:
        async with AsyncSession(test_engine, expire_on_commit=False) as waiter, \
                   AsyncSession(test_engine, expire_on_commit=False) as locker, \
                   AsyncSession(test_engine) as inspector:
            stale_post = await waiter.get(Post, post_id)
            stale_root = await waiter.get(Comment, root_id)
            waiter_pid = (await waiter.exec(select(func.pg_backend_pid()))).one()
            held_post = await lock_post(locker, post_id)
            task = asyncio.create_task(create_comment(waiter, post_id, actors[2][1],
                CreateCommentRequest(body=BODY, parent_id=root_id)))
            try:
                for _ in range(150):
                    blocked = (await inspector.exec(select(func.cardinality(func.pg_blocking_pids(waiter_pid))))).one()
                    if blocked:
                        break
                    await asyncio.sleep(.01)
                else:
                    pytest.fail("Reply did not reach PostgreSQL's post-row lock wait")
                if target == "root":
                    held_root = await locker.get(Comment, root_id)
                    held_root.author_hidden_at = datetime.now(timezone.utc)
                    await locker.flush()
                    await apply_comment_visibility_delta(locker, held_post, before=True, after=False)
                    expected = ConflictError
                else:
                    held_post.deleted_at = datetime.now(timezone.utc)
                    expected = NotFoundError
                await locker.commit()
                with pytest.raises(expected) as caught:
                    await asyncio.wait_for(task, timeout=5)
                assert caught.value.details["code"] == (
                    "COMMENT_UNAVAILABLE" if target == "root" else "RESOURCE_NOT_FOUND")
                assert stale_post.deleted_at is not None if target == "post" else stale_root.author_hidden_at is not None
                await waiter.rollback()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        async with AsyncSession(test_engine) as session:
            assert (await session.exec(select(func.count()).select_from(Comment).where(Comment.post_id == post_id))).one() == 1
            post = await session.get(Post, post_id)
            assert post.comment_count == (0 if target == "root" else 1)
    finally:
        async with AsyncSession(test_engine) as session:
            for table in (Comment, PostLike, PostRead):
                await session.exec(delete(table).where(table.post_id == post_id))
            await session.exec(delete(Post).where(Post.id == post_id))
            await session.exec(delete(Student).where(Student.id.in_([a[1] for a in actors])))
            await session.exec(delete(User).where(User.id.in_([a[0] for a in actors])))
            await session.commit()


@pytest.mark.asyncio
async def test_failed_commit_rolls_back_comment_and_counter(db_session, discussion_client, monkeypatch):
    post, actors = await seed(db_session)
    post_id = post.id
    await db_session.commit()

    async def fail_commit():
        raise RuntimeError("Injected commit failure; must never leak input or identity")

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "commit", fail_commit)
        response = await create(discussion_client, post_id, actors[1][0])
    assert response.status_code == 500
    assert response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    assert "Injected" not in response.text and BODY not in response.text
    await db_session.rollback()
    assert (await db_session.exec(select(func.count()).select_from(Comment).where(Comment.post_id == post_id))).one() == 0
    assert (await db_session.get(Post, post_id)).comment_count == 0


@pytest.mark.asyncio
async def test_replies_and_private_hidden_list_have_independent_keyset_pages(db_session, discussion_client):
    post, actors = await seed(db_session)
    owner, reader, _ = actors
    root = (await create(discussion_client, post.id, reader[0])).json()["id"]
    ids = [(await create(discussion_client, post.id, reader[0], root)).json()["id"] for _ in range(3)]
    replies_url = f"/api/posts/{post.id}/comments/{root}/replies"
    first = (await discussion_client.get(replies_url, params={"limit": 1}, headers=auth(reader[0]))).json()
    second = (await discussion_client.get(replies_url, params={"limit": 2, "cursor": first["next_cursor"]}, headers=auth(reader[0]))).json()
    assert [c["id"] for c in first["items"] + second["items"]] == ids
    assert first["has_more"] and not second["has_more"] and second["next_cursor"] is None
    assert all(c["reply_count"] == 0 for c in first["items"] + second["items"])
    for comment_id in ids:
        await discussion_client.put(f"/api/posts/{post.id}/comments/{comment_id}/author-hide", json={}, headers=auth(owner[0]))
    hidden_url = f"/api/me/posts/{post.id}/hidden-comments"
    first = (await discussion_client.get(hidden_url, params={"limit": 2}, headers=auth(owner[0]))).json()
    second = (await discussion_client.get(hidden_url, params={"limit": 2, "cursor": first["next_cursor"]}, headers=auth(owner[0]))).json()
    assert [c["id"] for c in first["items"] + second["items"]] == ids
    assert first["has_more"] and not second["has_more"] and second["next_cursor"] is None
    assert (await discussion_client.get(replies_url, headers=auth(reader[0]))).json()["items"] == []
    await db_session.refresh(post)
    assert post.comment_count == 1
