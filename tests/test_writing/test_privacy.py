"""Independent Q1 HTTP privacy/security checks, including durable failures."""
import json

import pytest
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.models.writing import AdminAuditLog, Comment, Post, PostLike, PostRead, Report
from tests.test_writing.test_concurrency import (
    auth, committed_actors, draft, published, writing_client,
    writing_committed_url, writing_session_factory,
)


def assert_masked(response, actor):
    assert response.status_code in (200, 201), response.text
    assert response.headers["cache-control"] == "private, no-store"
    for secret in (actor.user_id, actor.name, actor.email, actor.roll_number):
        if secret:
            assert secret not in response.text


def writing_routes():
    """Complete current contract inventory, not a handpicked success subset."""
    from app.api.endpoints.writing import posts, comments, collections, moderation
    return [route for router in (posts.router, posts.config_router, comments.router,
                                collections.router, moderation.router, moderation.admin_router)
            for route in router.routes]


def concrete_path(route):
    import re
    return "/api" + re.sub(r"\{[^}]+\}", "987654321", route.path)


@pytest.mark.parametrize("enabled", [True, False])
async def test_public_admin_signup_cannot_reveal_anonymous_author(
    writing_client, writing_session_factory, committed_actors, monkeypatch, enabled,
):
    a = committed_actors
    post = await published(writing_client, a["author"], anonymous=True)
    monkeypatch.setattr(settings, "WRITING_ENABLED", enabled)
    credentials = {"email": f"privacy-attacker-{post['id']}@{settings.UNIVERSITY_EMAIL_DOMAIN}",
                   "password": "Attacker123!", "name": f"Privacy Attacker {post['id']}"}

    # Start with no credentials, then try again as an ordinary authenticated user.
    for headers in ({}, auth(a["peer"])):
        signup = await writing_client.post("/api/auth/register/admin", headers=headers, json=credentials)
        assert signup.status_code == 403, signup.text
    login = await writing_client.post("/api/auth/login", json={
        "email": credentials["email"], "password": credentials["password"],
    })
    assert login.status_code == 401
    reveal_path = f"/api/admin/posts/{post['id']}/reveal-author"
    reason = {"reason": "Regression test for unauthorized author disclosure"}
    for headers in ({}, auth(a["peer"])):
        denied = await writing_client.post(reveal_path, headers=headers, json=reason)
        assert denied.status_code == 403
        assert a["author"].user_id not in denied.text and a["author"].name not in denied.text
    async with writing_session_factory() as verify:
        from app.models.user import User
        assert (await verify.exec(select(User).where(User.email == credentials["email"]))).first() is None
        assert (await verify.exec(select(AdminAuditLog).where(
            AdminAuditLog.target_type == "POST", AdminAuditLog.target_id == post["id"]))).all() == []

    # Trusted administrators retain audited reveal, even while writing is disabled.
    allowed = await writing_client.post(reveal_path, headers=auth(a["admin"]), json=reason)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["author"]["user_id"] == a["author"].user_id
    async with writing_session_factory() as verify:
        audit = await verify.get(AdminAuditLog, allowed.json()["audit_id"])
        assert audit is not None and audit.admin_id == a["admin"].user_id
        assert audit.action == "REVEAL_POST_AUTHOR" and audit.target_id == post["id"]


async def test_anonymous_cross_surface_http(writing_client, writing_session_factory, committed_actors, caplog):
    a = committed_actors
    post = await published(writing_client, a["author"], anonymous=True)
    pid = post["id"]
    base = f"/api/posts/{pid}"
    root = await writing_client.post(base + "/comments", headers=auth(a["peer"]),
                                    json={"body": "A reader discusses this writing. " * 3})
    assert root.status_code == 201
    cid = root.json()["id"]
    reply = await writing_client.post(base + "/comments", headers=auth(a["author"]),
        json={"body": "The anonymous author replies here. " * 3, "parent_id": cid})
    assert_masked(reply, a["author"])
    rid = reply.json()["id"]
    assert reply.json()["author"] is None and reply.json()["author_label"] == "AUTHOR"
    forbidden = await writing_client.post(base + "/comments", headers=auth(a["author"]),
                                         json={"body": "Cannot create an anonymous top-level comment. " * 2})
    assert forbidden.status_code == 400
    assert forbidden.json()["details"]["code"] == "ANONYMOUS_AUTHOR_REPLY_ONLY"
    report = await writing_client.post(base + "/reports", headers=auth(a["peer"]), json={"category": "OTHER"})
    assert_masked(report, a["author"])
    for viewer in ("author", "peer", "admin"):
        for path in ("/api/posts?limit=1", base, f"{base}/comments/{cid}/replies"):
            response = await writing_client.get(path, headers=auth(a[viewer]))
            assert_masked(response, a["author"])
            data = response.json()
            content = data["items"][0] if "items" in data else data
            assert content["author"] is None
            if "next_cursor" in data and data["next_cursor"]:
                import base64
                cursor = json.loads(base64.urlsafe_b64decode(data["next_cursor"] + "=="))
                assert set(cursor["key"]) == {"published_at", "post_id"}
    for path in (f"/api/admin/posts/{pid}", f"/api/admin/posts/{pid}/comments/{rid}",
                 "/api/admin/writing/reports", f"/api/admin/writing/reports/{report.json()['report_id']}"):
        response = await writing_client.get(path, headers=auth(a["admin"]))
        assert_masked(response, a["author"])
    for path in ("/api/me/posts", f"/api/me/posts/{pid}"):
        assert_masked(await writing_client.get(path, headers=auth(a["author"])), a["author"])
    profile = await writing_client.get(f"/api/students/{a['author'].student_id}/writing-profile", headers=auth(a["peer"]))
    assert profile.status_code == 200 and profile.json()["published_post_count"] == 0
    listing = await writing_client.get(f"/api/students/{a['author'].student_id}/posts", headers=auth(a["peer"]))
    assert listing.status_code == 200 and listing.json()["items"] == []
    collection = await writing_client.post("/api/collections", headers=auth(a["author"]), json={"name": "Private eligibility probe"})
    assert collection.status_code == 201
    member = await writing_client.put(f"/api/collections/{collection.json()['id']}/posts/{pid}", headers=auth(a["author"]), json={})
    assert member.status_code == 400 and member.json()["details"]["code"] == "COLLECTION_POST_NOT_ALLOWED"
    hidden = await writing_client.put(base + f"/comments/{rid}/author-hide", headers=auth(a["author"]), json={})
    assert hidden.status_code == 200
    private = await writing_client.get(f"/api/me/posts/{pid}/hidden-comments", headers=auth(a["author"]))
    assert_masked(private, a["author"])
    assert private.json()["items"][0]["author"] is None
    async with writing_session_factory() as verify:
        row = await verify.get(Post, pid)
        assert row.read_count == 0
        assert row.comment_count == 1
        assert (await verify.exec(select(func.count()).select_from(Comment).where(Comment.post_id == pid))).one() == 2
        assert (await verify.exec(select(func.count()).select_from(PostRead).where(PostRead.post_id == pid))).one() == 0
    assert a["author"].name not in caplog.text and a["author"].email not in caplog.text


@pytest.mark.parametrize("failure", ["insert", "commit"])
async def test_reveal_failure_never_queries_identity_or_commits_audit(writing_client, writing_session_factory, committed_actors, monkeypatch, caplog, capsys, failure):
    from app.services.writing import moderation
    a = committed_actors
    post = await published(writing_client, a["author"], anonymous=True)
    pid = post["id"]
    marker = a["author"].name + a["author"].email + a["author"].user_id
    identity_calls = []
    original_identities = moderation._identities

    async def tracked_identity(*args, **kwargs):
        identity_calls.append(True)
        return await original_identities(*args, **kwargs)

    monkeypatch.setattr(moderation, "_identities", tracked_identity)
    original_flush = AsyncSession.flush
    original_commit = AsyncSession.commit

    async def failing_flush(session, *args, **kwargs):
        auditing = any(isinstance(row, AdminAuditLog) for row in session.new)
        await original_flush(session, *args, **kwargs)
        if auditing:
            raise SQLAlchemyError(marker)

    async def failing_commit(session):
        raise SQLAlchemyError(marker)

    with monkeypatch.context() as fault:
        fault.setattr(settings, "DEBUG", True)
        fault.setattr(AsyncSession, "flush" if failure == "insert" else "commit",
                      failing_flush if failure == "insert" else failing_commit)
        response = await writing_client.post(f"/api/admin/posts/{pid}/reveal-author", headers=auth(a["admin"]),
                                            json={"reason": "Investigating a privacy acceptance test"})
    assert response.status_code == 500 and response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    assert response.headers["cache-control"] == "private, no-store"
    assert identity_calls == []
    captured = capsys.readouterr()
    for secret in (a["author"].name, a["author"].email, a["author"].user_id):
        assert secret not in response.text + caplog.text + captured.out + captured.err
    async with writing_session_factory() as verify:
        audits = (await verify.exec(select(AdminAuditLog).where(AdminAuditLog.target_type == "POST", AdminAuditLog.target_id == pid))).all()
        assert audits == []
    success = await writing_client.post(f"/api/admin/posts/{pid}/reveal-author", headers=auth(a["admin"]),
                                       json={"reason": "Investigating a privacy acceptance test"})
    assert success.status_code == 200 and success.json()["author"]["user_id"] == a["author"].user_id
    async with writing_session_factory() as verify:
        audit = await verify.get(AdminAuditLog, success.json()["audit_id"])
        assert audit is not None and audit.action == "REVEAL_POST_AUTHOR" and audit.target_id == pid


async def test_every_route_disabled_auth_and_no_store(writing_client, committed_actors, monkeypatch):
    a = committed_actors
    monkeypatch.setattr(settings, "WRITING_ENABLED", False)
    for route in writing_routes():
        method = sorted(route.methods)[0]
        path = concrete_path(route)
        is_admin = path.startswith("/api/admin/")
        response = await writing_client.request(method, path, headers=auth(a["admin"] if is_admin else a["peer"]),
                                               **({"json": {}} if route.body_field else {}))
        assert response.headers.get("cache-control") == "private, no-store", (method, path, response.text)
        if is_admin:
            assert response.status_code != 503, (method, path)
        elif path == "/api/writing/config":
            assert response.status_code == 200 and response.json()["enabled"] is False
        else:
            assert response.status_code == 503, (method, path, response.text)
            assert response.json()["details"]["code"] == "WRITING_DISABLED"
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    for route in writing_routes():
        for label, expected in (("inactive", 401), ("peer", 403), ("president", 403)):
            if label != "inactive" and not route.path.startswith("/admin/"):
                continue
            response = await writing_client.request(sorted(route.methods)[0], concrete_path(route), headers=auth(a[label]),
                                                   **({"json": {}} if route.body_field else {}))
            assert response.status_code == expected, (label, route.path, response.text)
            assert response.headers.get("cache-control") == "private, no-store"


async def test_every_route_debug_dependency_failure_redacted(writing_client, writing_session_factory, committed_actors, monkeypatch, caplog, capsys):
    a = committed_actors
    marker = "Q1_BOUND_IDENTITY_" + a["author"].email
    monkeypatch.setattr(settings, "DEBUG", True)

    async def fail_get(*args, **kwargs):
        raise SQLAlchemyError(marker)

    with monkeypatch.context() as fault:
        fault.setattr(AsyncSession, "get", fail_get)
        for route in writing_routes():
            response = await writing_client.request(sorted(route.methods)[0], concrete_path(route), headers=auth(a["admin"]),
                                                   **({"json": {}} if route.body_field else {}))
            assert response.status_code == 500, (route.path, response.text)
            assert response.headers.get("cache-control") == "private, no-store"
            assert marker not in response.text
            assert response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    captured = capsys.readouterr()
    assert marker not in caplog.text + captured.out + captured.err


async def test_all_mutation_validation_redacts_input(writing_client, committed_actors, monkeypatch, caplog, capsys):
    marker = "Q1_SECRET_VALIDATION_" + committed_actors["author"].email
    monkeypatch.setattr(settings, "DEBUG", True)
    for route in writing_routes():
        if not route.body_field:
            continue
        actor = committed_actors["admin" if route.path.startswith("/admin/") else "author"]
        response = await writing_client.request(sorted(route.methods)[0], concrete_path(route), headers=auth(actor),
                                               json={"unexpected": marker})
        assert response.status_code == 422, (route.path, response.text)
        assert marker not in response.text
        assert response.headers.get("cache-control") == "private, no-store"
        assert all("input" not in error and "ctx" not in error for error in response.json()["detail"])
    captured = capsys.readouterr()
    assert marker not in caplog.text + captured.out + captured.err
