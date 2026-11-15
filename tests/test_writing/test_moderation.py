"""B4 HTTP contracts, privacy, state transitions and audit fault injection."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.endpoints.writing.moderation import admin_router, router
from app.core.config import settings
from app.core.security import create_access_token
from app.models.enums import Department, UserType
from app.models.student import Student
from app.models.user import User
from app.models.writing import AdminAuditLog, Comment, Post, Report
from app.schemas.writing.moderation import CreateReportRequest
from app.services.writing import moderation as service
from app.services.writing.policy import apply_comment_visibility_delta, comment_is_visible, lock_post

pytestmark = pytest.mark.asyncio
REASON = "Review of reported campus content"
NOW = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def api(db_session, monkeypatch):
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.include_router(admin_router, prefix="/api")

    async def session_override():
        yield db_session

    app.dependency_overrides[get_session] = session_override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture
async def world(db_session, admin_user, student_user, student_profile):
    reader = User(id=str(uuid4()), email="reader@test.invalid", password_hash="unused",
                  name="Ordinary Reader", user_type=UserType.STUDENT)
    db_session.add(reader)
    await db_session.flush()
    profile = Student(user_id=reader.id, student_id="reader-roll", department=Department.CST, year=2)
    db_session.add(profile)
    await db_session.flush()
    post = Post(student_id=student_profile.id, body="Body " * 120,
                status="PUBLISHED", is_anonymous=True, published_at=NOW,
                published_date=NOW.date(), comment_count=2)
    draft = Post(student_id=student_profile.id, body="Secret body")
    db_session.add_all([post, draft])
    await db_session.flush()
    root = Comment(post_id=post.id, student_id=profile.id, body="Reader comment " * 5)
    db_session.add(root)
    await db_session.flush()
    reply = Comment(post_id=post.id, student_id=student_profile.id, parent_id=root.id,
                    body="Author reply " * 5)
    db_session.add(reply)
    await db_session.flush()
    result = SimpleNamespace(post=post.id, draft=draft.id, root=root.id, reply=reply.id,
        student=student_profile.id, user=student_user.id, name=student_user.name,
        admin=admin_user.id, reader=reader.id,
        ah={"Authorization": "Bearer " + create_access_token({"sub": admin_user.id})},
        sh={"Authorization": "Bearer " + create_access_token({"sub": student_user.id})},
        rh={"Authorization": "Bearer " + create_access_token({"sub": reader.id})})
    # Fault rollback must preserve seeds; global outer transaction still cleans up.
    await db_session.commit()
    return result


def assert_masked(payload, world):
    text = str(payload)
    assert world.user not in text
    assert world.name not in text
    assert "reporter_id" not in text
    assert "student_id" not in text  # only used on wholly anonymous projections


async def count(session, model):
    return (await session.exec(select(func.count()).select_from(model))).one()


async def test_exact_route_inventory_and_boundary(api):
    routes = [(r.path, next(iter(r.methods))) for r in [*router.routes, *admin_router.routes]]
    assert len(routes) == 14
    assert len(set(routes)) == 14
    schema = (await api.get("/openapi.json")).json()
    expected = {
        "/api/posts/{id}/reports": "post",
        "/api/posts/{id}/comments/{comment_id}/reports": "post",
        "/api/admin/writing/reports": "get",
        "/api/admin/writing/reports/{report_id}": "get",
        "/api/admin/writing/reports/{report_id}/resolve": "post",
        "/api/admin/writing/hidden-posts": "get",
        "/api/admin/posts/{id}": "get",
        "/api/admin/posts/{id}/hide": "post",
        "/api/admin/posts/{id}/restore": "post",
        "/api/admin/posts/{id}/comments/{comment_id}": "get",
        "/api/admin/posts/{id}/comments/{comment_id}/hide": "post",
        "/api/admin/posts/{id}/comments/{comment_id}/restore": "post",
        "/api/admin/posts/{id}/reveal-author": "post",
        "/api/admin/writing/audit-log": "get",
    }
    for path, method in expected.items():
        assert method in schema["paths"][path]


async def test_report_lifetime_dedup_resolution_and_masking(api, db_session, world):
    path = f"/api/posts/{world.post}/reports"
    first = await api.post(path, headers=world.rh, json={"category": "SPAM", "details": "Original explanation"})
    assert first.status_code == 200
    assert set(first.json()) == {"report_id", "status"}
    report_id = first.json()["report_id"]
    resolve_path = f"/api/admin/writing/reports/{report_id}/resolve"
    result = await api.post(resolve_path, headers=world.ah, json={"resolution": "NO_ACTION", "reason": REASON})
    assert result.json() == {"report_id": report_id, "status": "RESOLVED", "resolution": "NO_ACTION"}
    retry = await api.post(path, headers=world.rh, json={"category": "OTHER", "details": "Do not overwrite"})
    assert retry.json() == {"report_id": report_id, "status": "RESOLVED"}
    assert await count(db_session, Report) == 1
    detail = await api.get(f"/api/admin/writing/reports/{report_id}", headers=world.ah)
    assert detail.status_code == 200
    assert detail.json()["details"] == "Original explanation"
    assert detail.json()["inspection"]["content"]["author"] is None
    assert_masked(detail.json(), world)
    assert (await api.post(resolve_path, headers=world.ah, json={"resolution": "NO_ACTION", "reason": REASON})).status_code == 200
    assert await count(db_session, AdminAuditLog) == 1
    conflict = await api.post(resolve_path, headers=world.ah, json={"resolution": "ACTION_TAKEN", "reason": REASON})
    assert conflict.status_code == 409
    assert conflict.json()["details"]["code"] == "REPORT_ALREADY_RESOLVED"
    post = await db_session.get(Post, world.post)
    assert post.hidden_at is None and post.deleted_at is None
    assert (await api.get("/api/admin/writing/reports", headers=world.ah)).json()["items"] == []
    resolved = await api.get("/api/admin/writing/reports?status=RESOLVED", headers=world.ah)
    assert len(resolved.json()["items"]) == 1
    assert_masked(resolved.json(), world)


async def test_masked_inspections_include_removed_content_and_no_reads(api, db_session, world):
    for path in [f"/api/admin/posts/{world.post}", f"/api/admin/posts/{world.post}/comments/{world.reply}"]:
        response = await api.get(path, headers=world.ah)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert_masked(response.json(), world)
        assert response.json()["content"]["body"]
        assert response.json()["content"]["author"] is None
    reply = (await api.get(f"/api/admin/posts/{world.post}/comments/{world.reply}", headers=world.ah)).json()
    assert reply["content"]["author_label"] == "AUTHOR"
    assert reply["content"]["is_post_author"] is True
    root = (await api.get(f"/api/admin/posts/{world.post}/comments/{world.root}", headers=world.ah)).json()
    assert root["content"]["author"]["name"] == "Ordinary Reader"
    post = await db_session.get(Post, world.post)
    post.deleted_at = NOW
    comment = await db_session.get(Comment, world.reply)
    comment.deleted_at = NOW
    await apply_comment_visibility_delta(db_session, post, before=True, after=False)
    db_session.add_all([post, comment])
    await db_session.commit()
    assert (await api.get(f"/api/admin/posts/{world.post}", headers=world.ah)).status_code == 200
    removed = await api.get(f"/api/admin/posts/{world.post}/comments/{world.reply}", headers=world.ah)
    assert removed.json()["moderation"]["deleted_at"] is not None
    assert_masked(removed.json(), world)
    assert post.read_count == 0
    assert await count(db_session, AdminAuditLog) == 0


async def test_reports_require_effective_visibility_but_allow_reply_under_tombstone(api, db_session, world):
    root = await db_session.get(Comment, world.root)
    root.author_hidden_at = NOW
    db_session.add(root)
    await db_session.commit()
    root_path = f"/api/posts/{world.post}/comments/{world.root}/reports"
    reply_path = f"/api/posts/{world.post}/comments/{world.reply}/reports"
    assert (await api.post(root_path, headers=world.rh, json={"category": "SPAM"})).status_code == 404
    receipt = await api.post(reply_path, headers=world.rh, json={"category": "SPAM"})
    assert receipt.status_code == 200
    assert (await api.post(reply_path, headers=world.rh, json={"category": "OTHER"})).json() == receipt.json()
    detail = await api.get(f"/api/admin/writing/reports/{receipt.json()['report_id']}", headers=world.ah)
    assert_masked(detail.json(), world)
    assert detail.json()["target"] == {"type": "COMMENT", "id": world.reply, "post_id": world.post}
    await api.post(f"/api/admin/posts/{world.post}/hide", headers=world.ah, json={"reason": REASON})
    assert (await api.post(reply_path, headers=world.rh, json={"category": "SPAM"})).status_code == 404
    assert (await api.post(f"/api/posts/{world.post}/reports", headers=world.rh, json={"category": "SPAM"})).status_code == 404
    assert await count(db_session, Report) == 1


async def test_post_visibility_idempotence_hidden_queue_and_delete_terminal(api, db_session, world):
    path = f"/api/admin/posts/{world.post}"
    hidden = await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})
    assert hidden.json()["hidden"] is True
    assert (await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})).json() == hidden.json()
    assert await count(db_session, AdminAuditLog) == 1
    queue = await api.get("/api/admin/writing/hidden-posts", headers=world.ah)
    assert len(queue.json()["items"]) == 1
    assert_masked(queue.json(), world)
    restored = await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})
    assert restored.json() == {"post_id": world.post, "hidden": False, "hidden_at": None}
    await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})
    assert await count(db_session, AdminAuditLog) == 2
    post = await db_session.get(Post, world.post)
    assert post.comment_count == 2 and post.version == 1 and post.updated_at is not None
    await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})
    post.deleted_at = NOW
    db_session.add(post)
    await db_session.commit()
    assert (await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})).status_code == 404
    await db_session.refresh(post)
    assert post.deleted_at is not None and post.hidden_at is not None
    assert (await api.get("/api/admin/writing/hidden-posts", headers=world.ah)).json()["items"] == []
    assert (await api.post(path + "/reveal-author", headers=world.ah, json={"reason": REASON})).status_code == 200


@pytest.mark.parametrize("author_hidden", [False, True])
async def test_independent_comment_flags_and_stored_counter_on_hidden_post(api, db_session, world, author_hidden):
    comment = await db_session.get(Comment, world.root)
    if author_hidden:
        post = await lock_post(db_session, world.post)
        before = comment_is_visible(comment)
        comment.author_hidden_at = NOW
        await apply_comment_visibility_delta(db_session, post, before=before, after=comment_is_visible(comment))
        db_session.add(comment)
        await db_session.commit()
    await api.post(f"/api/admin/posts/{world.post}/hide", headers=world.ah, json={"reason": REASON})
    path = f"/api/admin/posts/{world.post}/comments/{world.root}"
    hidden = await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})
    assert hidden.json() == {"comment_id": world.root, "admin_hidden": True, "comment_count": 1}
    await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})
    assert await count(db_session, AdminAuditLog) == 2  # post + first comment hide
    restored = await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})
    assert restored.json()["comment_count"] == (1 if author_hidden else 2)
    await db_session.refresh(comment)
    assert (comment.author_hidden_at is not None) == author_hidden
    assert comment.admin_hidden_at is None and comment.admin_hidden_by is None and comment.admin_hidden_reason is None
    post = await lock_post(db_session, world.post)
    before = comment_is_visible(comment)
    comment.deleted_at = NOW
    await apply_comment_visibility_delta(db_session, post, before=before, after=False)
    db_session.add(comment)
    await db_session.commit()
    assert (await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})).status_code == 404


async def test_reveal_commits_before_identity_query_and_constructs_fresh_audits(api, db_session, world, monkeypatch):
    committed = False
    original_commit = db_session.commit
    original_identities = service._identities
    original_response = service.RevealAuthorResponse

    async def commit():
        nonlocal committed
        await original_commit()
        committed = True

    async def identities(*args):
        assert committed, "Identity must not be queried before audit commits"
        assert await count(db_session, AdminAuditLog) >= 1
        return await original_identities(*args)

    def response(**kwargs):
        assert committed, "Reveal DTO must not be built before audit commits"
        return original_response(**kwargs)

    monkeypatch.setattr(db_session, "commit", commit)
    monkeypatch.setattr(service, "_identities", identities)
    monkeypatch.setattr(service, "RevealAuthorResponse", response)
    path = f"/api/admin/posts/{world.post}/reveal-author"
    first = await api.post(path, headers=world.ah, json={"reason": REASON})
    assert first.status_code == 200
    assert first.json()["author"] == {"student_id": world.student, "user_id": world.user, "name": world.name}
    second = await api.post(path, headers=world.ah, json={"reason": REASON})
    assert second.status_code == 200
    assert first.json()["audit_id"] != second.json()["audit_id"]
    assert await count(db_session, AdminAuditLog) == 2


@pytest.mark.parametrize("fault", ["insert", "commit"])
@pytest.mark.parametrize("action", ["reveal-author", "hide", "restore", "comment-hide", "comment-restore", "resolve"])
async def test_audit_failure_rolls_back_and_never_discloses(api, db_session, world, monkeypatch, caplog, fault, action):
    restoring = action in {"restore", "comment-restore"}
    if restoring:
        suffix = f"comments/{world.root}/hide" if action == "comment-restore" else "hide"
        assert (await api.post(f"/api/admin/posts/{world.post}/{suffix}", headers=world.ah,
                               json={"reason": REASON})).status_code == 200
    if action == "resolve":
        receipt = await api.post(f"/api/posts/{world.post}/reports", headers=world.rh, json={"category": "SPAM"})
        report_id = receipt.json()["report_id"]
        path = f"/api/admin/writing/reports/{report_id}/resolve"
        body = {"reason": REASON, "resolution": "NO_ACTION"}
    else:
        suffix = f"comments/{world.root}/{action.split('-')[1]}" if action.startswith("comment-") else action
        path = f"/api/admin/posts/{world.post}/{suffix}"
        body = {"reason": REASON}
    original_flush = db_session.flush
    original_commit = db_session.commit
    identity_spy = AsyncMock(side_effect=AssertionError("Identity accessed on failed audit"))
    if action == "reveal-author":
        monkeypatch.setattr(service, "_identities", identity_spy)
    sensitive = f"SQL parameters student_id={world.student} user_id={world.user} name={world.name}"

    async def fail_insert(*args, **kwargs):
        if any(isinstance(row, AdminAuditLog) for row in db_session.new):
            raise SQLAlchemyError(sensitive)
        return await original_flush(*args, **kwargs)

    async def fail_commit():
        # Both visibility mutation and audit insert have reached the DB, but not commit.
        await original_flush()
        raise SQLAlchemyError(sensitive)

    rollback = AsyncMock(wraps=db_session.rollback)
    monkeypatch.setattr(db_session, "rollback", rollback)
    monkeypatch.setattr(settings, "DEBUG", True)
    if fault == "insert":
        monkeypatch.setattr(db_session, "flush", fail_insert)
    else:
        monkeypatch.setattr(db_session, "commit", fail_commit)
    response = await api.post(path, headers=world.ah, json=body)
    assert response.status_code == 500
    assert response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    assert_masked(response.json(), world)
    assert world.user not in caplog.text and world.name not in caplog.text and sensitive not in caplog.text
    rollback.assert_awaited_once()
    identity_spy.assert_not_awaited()
    monkeypatch.setattr(db_session, "flush", original_flush)
    monkeypatch.setattr(db_session, "commit", original_commit)
    assert await count(db_session, AdminAuditLog) == int(restoring)
    post = await db_session.get(Post, world.post)
    assert (post.hidden_at is not None) == (action == "restore")
    assert post.comment_count == (1 if action == "comment-restore" else 2)
    comment = await db_session.get(Comment, world.root)
    assert (comment.admin_hidden_at is not None) == (action == "comment-restore")
    if action == "resolve":
        report = await db_session.get(Report, report_id)
        assert report.status == "OPEN" and report.resolution is None


async def test_permissions_validation_disabled_and_draft_privacy(api, db_session, world, monkeypatch):
    admin_paths = [
        ("get", "/api/admin/writing/reports", None),
        ("get", "/api/admin/writing/reports/123", None),
        ("post", "/api/admin/writing/reports/123/resolve", {"resolution": "NO_ACTION", "reason": REASON}),
        ("get", "/api/admin/writing/hidden-posts", None),
        ("get", "/api/admin/writing/audit-log", None),
        ("get", f"/api/admin/posts/{world.post}", None),
        ("get", f"/api/admin/posts/{world.post}/comments/{world.reply}", None),
    ]
    for action in ["hide", "restore", "reveal-author", f"comments/{world.reply}/hide", f"comments/{world.reply}/restore"]:
        admin_paths.append(("post", f"/api/admin/posts/{world.post}/{action}", {"reason": REASON}))
    for method, path, body in admin_paths:
        response = await api.request(method, path, headers=world.sh, **({"json": body} if body else {}))
        assert response.status_code == 403, path
    for suffix in ["", "/reveal-author", "/hide", "/restore"]:
        path = f"/api/admin/posts/{world.draft}{suffix}"
        response = await api.get(path, headers=world.ah) if not suffix else await api.post(path, headers=world.ah, json={"reason": REASON})
        assert response.status_code == 404
        assert "Secret" not in response.text
    path = f"/api/admin/posts/{world.post}/reveal-author"
    for body, status in [({}, 422), ({"reason": "short"}, 400), ({"reason": REASON, "student_id": world.student}, 422)]:
        response = await api.post(path, headers=world.ah, json=body)
        assert response.status_code == status
        assert world.user not in response.text and world.name not in response.text
        assert "input" not in response.text and "ctx" not in response.text
    assert await count(db_session, AdminAuditLog) == 0
    monkeypatch.setattr(settings, "WRITING_ENABLED", False)
    for suffix in ["reports", f"comments/{world.reply}/reports"]:
        response = await api.post(f"/api/posts/{world.post}/{suffix}", headers=world.ah, json={"category": "SPAM"})
        assert response.status_code == 503
    assert (await api.get(f"/api/admin/posts/{world.post}", headers=world.ah)).status_code == 200
    assert (await api.post(path, headers=world.ah, json={"reason": REASON})).status_code == 200
    admin = await db_session.get(User, world.admin)
    admin.is_active = False
    db_session.add(admin)
    await db_session.commit()
    assert (await api.get("/api/admin/writing/reports", headers=world.ah)).status_code == 401


async def test_all_queue_keysets_ties_filters_and_terminal_pages(api, db_session, world):
    posts = []
    for day in range(1, 5):
        published = NOW - timedelta(days=day)
        post = Post(student_id=world.student, body="Body " * 120,
            status="PUBLISHED", is_anonymous=True, published_at=published, published_date=published.date(),
            hidden_at=NOW, hidden_by_admin_id=world.admin, hidden_reason=REASON,
            deleted_at=NOW if day == 4 else None)
        db_session.add(post)
        await db_session.flush()
        posts.append(post.id)
        db_session.add(Report(reporter_id=world.reader, post_id=post.id, category="SPAM", created_at=NOW))
        db_session.add(AdminAuditLog(admin_id=world.admin, action="HIDE_POST", target_type="POST",
            target_id=post.id, reason=REASON, created_at=NOW))
    await db_session.commit()
    for endpoint, expected in [("reports", 4), ("hidden-posts", 3), ("audit-log", 4)]:
        path = "/api/admin/writing/" + endpoint
        first = await api.get(path, headers=world.ah, params={"limit": 2})
        assert first.status_code == 200
        data = first.json()
        assert data["has_more"] is True and data["next_cursor"]
        second = await api.get(path, headers=world.ah, params={"limit": 2, "cursor": data["next_cursor"]})
        assert second.status_code == 200
        end = second.json()
        assert end["has_more"] is False and end["next_cursor"] is None
        items = data["items"] + end["items"]
        ids = [item["content"]["id"] if endpoint == "hidden-posts" else item["id"] for item in items]
        assert len(ids) == expected and len(set(ids)) == expected and ids == sorted(ids, reverse=True)
        if endpoint != "audit-log":
            assert_masked(items, world)
        assert (await api.get(path, headers=world.ah, params={"cursor": "bad"})).status_code == 400
        for limit in [0, 51]:
            assert (await api.get(path, headers=world.ah, params={"limit": limit})).status_code == 422
    for query in ["target_type=POST", f"target_id={posts[0]}", "target_type=USER&target_id=1"]:
        response = await api.get("/api/admin/writing/audit-log?" + query, headers=world.ah)
        assert response.status_code == 400
        assert response.json()["details"]["code"] == "INVALID_FILTER"
    filtered = await api.get(f"/api/admin/writing/audit-log?target_type=POST&target_id={posts[0]}", headers=world.ah)
    assert len(filtered.json()["items"]) == 1
    assert (await api.get("/api/admin/writing/reports?status=INVALID", headers=world.ah)).status_code == 400
    report_ids = (await db_session.exec(select(Report.id).order_by(Report.id))).all()
    for report_id in report_ids[:2]:
        response = await api.post(f"/api/admin/writing/reports/{report_id}/resolve", headers=world.ah,
            json={"resolution": "NO_ACTION", "reason": REASON})
        assert response.status_code == 200
    first = (await api.get("/api/admin/writing/reports?status=RESOLVED&limit=1", headers=world.ah)).json()
    second = (await api.get("/api/admin/writing/reports", headers=world.ah,
        params={"status": "RESOLVED", "limit": 1, "cursor": first["next_cursor"]})).json()
    assert [first["items"][0]["id"], second["items"][0]["id"]] == sorted(report_ids[:2], reverse=True)
    assert second["has_more"] is False and second["next_cursor"] is None


async def test_comment_lock_follows_post_and_cross_post_target_is_404(api, db_session, world, monkeypatch):
    calls = []
    original_post, original_comment = service.lock_post, service._comment

    async def post_lock(*args, **kwargs):
        calls.append("post")
        return await original_post(*args, **kwargs)

    async def comment_lock(*args, **kwargs):
        if kwargs.get("lock"):
            calls.append("comment")
        return await original_comment(*args, **kwargs)

    monkeypatch.setattr(service, "lock_post", post_lock)
    monkeypatch.setattr(service, "_comment", comment_lock)
    await api.post(f"/api/admin/posts/{world.post}/comments/{world.reply}/hide", headers=world.ah, json={"reason": REASON})
    assert calls == ["post", "comment"]
    calls.clear()
    await api.post(f"/api/posts/{world.post}/comments/{world.root}/reports", headers=world.rh, json={"category": "SPAM"})
    assert calls == ["post", "comment"]
    other = Post(student_id=world.student, status="PUBLISHED", published_at=NOW - timedelta(days=1),
        published_date=(NOW - timedelta(days=1)).date(), body="Body " * 120)
    db_session.add(other)
    await db_session.commit()
    response = await api.post(f"/api/admin/posts/{other.id}/comments/{world.root}/hide", headers=world.ah, json={"reason": REASON})
    assert response.status_code == 404


async def test_author_restore_cannot_override_admin_and_replies_count_independently(api, db_session, world):
    async def author_flag(hidden):
        post = await lock_post(db_session, world.post)
        comment = await db_session.get(Comment, world.root)
        before = comment_is_visible(comment)
        comment.author_hidden_at = NOW if hidden else None
        db_session.add(comment)
        await apply_comment_visibility_delta(db_session, post, before=before, after=comment_is_visible(comment))
        await db_session.commit()
        return post.comment_count

    path = f"/api/admin/posts/{world.post}/comments/{world.root}"
    assert (await api.post(path + "/hide", headers=world.ah, json={"reason": REASON})).json()["comment_count"] == 1
    assert await author_flag(True) == 1
    assert await author_flag(False) == 1
    restored = await api.post(path + "/restore", headers=world.ah, json={"reason": REASON})
    assert restored.json()["comment_count"] == 2
    # Root hiding must not hide its visible direct reply or subtract it from counts.
    assert await author_flag(True) == 1
    reply_path = f"/api/admin/posts/{world.post}/comments/{world.reply}"
    assert (await api.post(reply_path + "/hide", headers=world.ah, json={"reason": REASON})).json()["comment_count"] == 0
    assert (await api.post(reply_path + "/restore", headers=world.ah, json={"reason": REASON})).json()["comment_count"] == 1
    assert await author_flag(False) == 2
    actual = (await db_session.exec(select(func.count()).select_from(Comment).where(
        Comment.post_id == world.post, Comment.deleted_at.is_(None),
        Comment.author_hidden_at.is_(None), Comment.admin_hidden_at.is_(None)))).one()
    assert (await db_session.get(Post, world.post)).comment_count == actual


async def test_report_validation_admin_reporting_and_no_identity_echo(api, db_session, world):
    path = f"/api/posts/{world.post}/reports"
    for payload, status in [
        ({"category": "INVALID"}, 422),
        ({"category": "SPAM", "details": None}, 422),
        ({"category": "SPAM", "details": "x" * 2001}, 400),
        ({"category": "SPAM", "details": "private\u0000identity"}, 400),
        ({"category": "SPAM", "reporter_id": world.user}, 422),
    ]:
        response = await api.post(path, headers=world.ah, json=payload)
        assert response.status_code == status
        assert world.user not in response.text and "private" not in response.text
    assert await count(db_session, Report) == 0
    receipt = await api.post(path, headers=world.ah, json={"category": "OTHER", "details": "  e\u0301\r\nreview  "})
    assert receipt.status_code == 200
    report = await db_session.get(Report, receipt.json()["report_id"])
    assert report.details == "é\nreview" and report.reporter_id == world.admin
    assert (await api.post(path, json={"category": "SPAM"})).status_code in {401, 403}
    assert (await api.post(f"/api/posts/{world.draft}/reports", headers=world.ah, json={"category": "SPAM"})).status_code == 404


async def test_named_reveal_still_requires_reason_and_preserves_publication(api, db_session, world):
    post = await db_session.get(Post, world.post)
    post.is_anonymous = False
    db_session.add(post)
    await db_session.commit()
    before = (post.published_at, post.published_date, post.version, post.updated_at, post.student_id)
    path = f"/api/admin/posts/{world.post}"
    assert (await api.post(path + "/reveal-author", headers=world.ah, json={})).status_code == 422
    named = await api.get(path, headers=world.ah)
    assert named.json()["content"]["author"] == {"student_id": world.student, "name": world.name}
    assert "user_id" not in named.text
    for action in ["hide", "restore", "reveal-author"]:
        assert (await api.post(path + "/" + action, headers=world.ah, json={"reason": "  " + REASON + "  "})).status_code == 200
    await db_session.refresh(post)
    assert before == (post.published_at, post.published_date, post.version, post.updated_at, post.student_id)
    audits = (await db_session.exec(select(AdminAuditLog).order_by(AdminAuditLog.id))).all()
    assert [r.action for r in audits] == ["HIDE_POST", "RESTORE_POST", "REVEAL_POST_AUTHOR"]
    assert all(r.reason == REASON and r.target_id == world.post and r.admin_id == world.admin for r in audits)


@pytest.mark.parametrize("scenario", ["dedup", "hide-first", "report-first", "comment-after-hide", "comment-after-delete"])
async def test_real_independent_session_serialization(test_engine, scenario):
    """Committed seeds, independent connections; no rollback-fixture race illusion."""
    async with AsyncSession(test_engine, expire_on_commit=False) as seed:
        uid, aid = str(uuid4()), str(uuid4())
        author = User(id=uid, email=f"{uid}@test.invalid", name="Race Author", password_hash="unused", user_type=UserType.STUDENT)
        reporter = User(id=aid, email=f"{aid}@test.invalid", name="Race Admin", password_hash="unused", user_type=UserType.ADMIN)
        seed.add_all([author, reporter])
        await seed.flush()
        student = Student(user_id=uid, student_id=uid, department=Department.CST, year=1)
        seed.add(student)
        await seed.flush()
        post = Post(student_id=student.id, body="Body " * 120,
                    status="PUBLISHED", published_at=NOW, published_date=NOW.date(), comment_count=1)
        seed.add(post)
        await seed.flush()
        comment = Comment(post_id=post.id, student_id=student.id, body="Concurrent comment " * 5)
        seed.add(comment)
        await seed.commit()
        post_id, student_id, comment_id = post.id, student.id, comment.id
    try:
        async def submit():
            async with AsyncSession(test_engine, expire_on_commit=False) as session:
                user = await session.get(User, aid)
                return await service.create_report(session, user, post_id, CreateReportRequest(category="SPAM"))

        if scenario == "dedup":
            receipts = await asyncio.wait_for(asyncio.gather(submit(), submit()), timeout=15)
            assert receipts[0] == receipts[1]
        else:
            started = asyncio.Event()
            async with AsyncSession(test_engine, expire_on_commit=False) as holder:
                locked = await lock_post(holder, post_id)
                admin = await holder.get(User, aid)

                async def contender():
                    async with AsyncSession(test_engine, expire_on_commit=False) as session:
                        user = await session.get(User, aid)
                        started.set()
                        if scenario == "report-first":
                            return await service.set_post_hidden(session, user, post_id, REASON, hidden=True)
                        if scenario.startswith("comment-after-"):
                            return await service.set_comment_hidden(session, user, post_id, comment_id, REASON, hidden=True)
                        return await service.create_report(session, user, post_id, CreateReportRequest(category="SPAM"))

                task = asyncio.create_task(contender())
                await asyncio.wait_for(started.wait(), timeout=10)
                if scenario == "report-first":
                    await service.create_report(holder, admin, post_id, CreateReportRequest(category="SPAM"))
                elif scenario == "comment-after-delete":
                    locked.deleted_at = NOW
                    holder.add(locked)
                    await holder.commit()
                else:
                    await service.set_post_hidden(holder, admin, post_id, REASON, hidden=True)
                if scenario in {"hide-first", "comment-after-delete"}:
                    from app.exceptions import NotFoundError
                    with pytest.raises(NotFoundError):
                        await asyncio.wait_for(task, timeout=15)
                else:
                    await asyncio.wait_for(task, timeout=15)
        async with AsyncSession(test_engine) as verify:
            expected_reports = int(scenario in {"dedup", "report-first"})
            assert (await verify.exec(select(func.count()).select_from(Report).where(Report.post_id == post_id))).one() == expected_reports
            post = await verify.get(Post, post_id)
            assert post.comment_count == (0 if scenario == "comment-after-hide" else 1)
            if scenario == "comment-after-delete":
                assert post.deleted_at is not None
                comment = await verify.get(Comment, comment_id)
                assert comment.admin_hidden_at is None
    finally:
        async with AsyncSession(test_engine) as cleanup:
            from sqlalchemy import delete
            await cleanup.exec(delete(Report).where(Report.post_id == post_id))
            await cleanup.exec(delete(AdminAuditLog).where(AdminAuditLog.target_id.in_([post_id, comment_id]),
                AdminAuditLog.admin_id == aid))
            await cleanup.exec(delete(Comment).where(Comment.id == comment_id))
            await cleanup.exec(delete(Post).where(Post.id == post_id))
            await cleanup.exec(delete(Student).where(Student.id == student_id))
            await cleanup.exec(delete(User).where(User.id.in_([uid, aid])))
            await cleanup.commit()
