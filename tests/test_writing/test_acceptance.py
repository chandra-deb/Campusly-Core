"""Q1 independent cross-package acceptance; response AND committed effects."""
import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.writing import AdminAuditLog, CollectionPost, Comment, Post, Report
from tests.test_writing.test_concurrency import (
    auth, committed_actors, draft, published, race, writing_client,
    writing_committed_url, writing_session_factory,
)

REASON = {"reason": "Q1 independent moderation acceptance"}


async def comment(client, actor, pid, parent=None):
    response = await client.post(f"/api/posts/{pid}/comments", headers=auth(actor),
        json={"body": "Meaningful discussion from this reader. " * 3, "parent_id": parent})
    assert response.status_code == 201, response.text
    return response.json()


async def test_main_registers_every_contract_route_once():
    from app.main import app
    from tests.test_writing.test_privacy import writing_routes
    for expected in writing_routes():
        matches = [route for route in app.routes if getattr(route, "endpoint", None) == expected.endpoint]
        assert len(matches) == 1, expected.path
        assert matches[0].path == "/api" + expected.path
        assert matches[0].methods == expected.methods


@pytest.mark.parametrize("transition", ["hide", "delete"])
async def test_joined_visibility_private_exceptions_and_daily_slot(writing_client, writing_session_factory, committed_actors, transition):
    a = committed_actors
    post = await published(writing_client, a["author"])
    pid = post["id"]
    base = f"/api/posts/{pid}"
    root = await comment(writing_client, a["peer"], pid)
    reply = await comment(writing_client, a["author"], pid, root["id"])
    collection = await writing_client.post("/api/collections", headers=auth(a["author"]), json={"name": "Visibility collection"})
    assert collection.status_code == 201
    col = collection.json()["id"]
    assert (await writing_client.put(f"/api/collections/{col}/posts/{pid}", headers=auth(a["author"]), json={})).status_code == 200
    if transition == "hide":
        changed = await writing_client.post(f"/api/admin/posts/{pid}/hide", headers=auth(a["admin"]), json=REASON)
        assert changed.status_code == 200
    else:
        assert (await writing_client.delete(base, headers=auth(a["author"]))).status_code == 204
    for label in ("peer", "author", "admin"):
        for path in (base, base + "/comments", base + f"/comments/{root['id']}/replies"):
            response = await writing_client.get(path, headers=auth(a[label]))
            assert response.status_code == 404 and response.json()["details"]["code"] == "RESOURCE_NOT_FOUND"
            assert post["body"] not in response.text
    for path in ("/api/posts", f"/api/students/{a['author'].student_id}/posts", f"/api/collections/{col}/posts"):
        response = await writing_client.get(path, headers=auth(a["peer"]))
        assert response.status_code == 200 and pid not in [p["id"] for p in response.json()["items"]]
    for path, key in ((f"/api/students/{a['author'].student_id}/writing-profile", "published_post_count"),
                      (f"/api/collections/{col}", "visible_post_count")):
        response = await writing_client.get(path, headers=auth(a["peer"]))
        assert response.status_code == 200 and response.json()[key] == 0
    for suffix, body in (("likes", {}), ("reads", {}), ("comments", {"body": "A rejected hidden-parent comment. " * 3}),
                         ("reports", {"category": "OTHER"}), (f"comments/{reply['id']}/reports", {"category": "OTHER"})):
        response = await writing_client.post(base + "/" + suffix, headers=auth(a["peer"]), json=body)
        assert response.status_code == 404 and response.json()["details"]["code"] == "RESOURCE_NOT_FOUND"
    owner = await writing_client.get(f"/api/me/posts/{pid}", headers=auth(a["author"]))
    assert owner.status_code == (200 if transition == "hide" else 404)
    assert (await writing_client.get(f"/api/admin/posts/{pid}", headers=auth(a["admin"]))).status_code == 200
    next_draft = await draft(writing_client, a["author"], anonymous=True)
    conflict = await writing_client.post(f"/api/posts/{next_draft['id']}/publish", headers=auth(a["author"]), json={"expected_version": 1})
    assert conflict.status_code == 409 and conflict.json()["details"]["code"] == "DAILY_POST_LIMIT_REACHED"
    state = await writing_client.get("/api/me/writing-state", headers=auth(a["author"]))
    assert state.status_code == 200 and state.json()["can_publish"] is False
    if transition == "hide":
        assert (await writing_client.post(f"/api/admin/posts/{pid}/restore", headers=auth(a["admin"]), json=REASON)).status_code == 200
        assert (await writing_client.get(base, headers=auth(a["peer"]))).status_code == 200
    else:
        assert (await writing_client.post(f"/api/admin/posts/{pid}/restore", headers=auth(a["admin"]), json=REASON)).status_code == 404
    async with writing_session_factory() as verify:
        row = await verify.get(Post, pid)
        assert row.published_at is not None and row.comment_count == 2 and row.read_count == row.like_count == 0
        assert (row.deleted_at is not None) == (transition == "delete")
        assert await verify.get(CollectionPost, (col, pid)) is not None
        assert (await verify.get(Post, next_draft["id"])).status == "DRAFT"
        assert (await verify.exec(select(Report).where(Report.post_id == pid))).all() == []


async def test_tombstone_reply_visibility_and_depth(writing_client, writing_session_factory, committed_actors):
    a = committed_actors
    post = await published(writing_client, a["author"], anonymous=True)
    pid = post["id"]
    base = f"/api/posts/{pid}"
    root = await comment(writing_client, a["peer"], pid)
    reply = await comment(writing_client, a["author"], pid, root["id"])
    depth = await writing_client.post(base + "/comments", headers=auth(a["peer"]), json={"body": "Rejected grandchildren discussion. " * 3, "parent_id": reply["id"]})
    assert depth.status_code == 400 and depth.json()["details"]["code"] == "REPLY_DEPTH_EXCEEDED"
    assert (await writing_client.delete(base + f"/comments/{root['id']}", headers=auth(a["peer"]))).status_code == 204
    roots = await writing_client.get(base + "/comments", headers=auth(a["peer"]))
    assert roots.status_code == 200
    tomb = roots.json()["items"][0]
    assert tomb["id"] == root["id"] and tomb["body"] is tomb["author"] is None
    assert tomb["author_label"] == "UNAVAILABLE" and tomb["unavailable"] and tomb["reply_count"] == 1
    assert tomb["is_post_author"] is False
    replies = await writing_client.get(base + f"/comments/{root['id']}/replies", headers=auth(a["admin"]))
    assert replies.status_code == 200 and replies.json()["items"][0]["author"] is None
    rejected = await writing_client.post(base + "/comments", headers=auth(a["peer"]), json={"body": "Cannot reply to a removed root. " * 3, "parent_id": root["id"]})
    assert rejected.status_code == 409 and rejected.json()["details"]["code"] == "COMMENT_UNAVAILABLE"
    assert (await writing_client.post(base + f"/comments/{root['id']}/reports", headers=auth(a["peer"]), json={"category": "OTHER"})).status_code == 404
    assert (await writing_client.post(base + f"/comments/{reply['id']}/reports", headers=auth(a["peer"]), json={"category": "OTHER"})).status_code == 200
    async with writing_session_factory() as verify:
        assert (await verify.get(Post, pid)).comment_count == 1
        rows = (await verify.exec(select(Comment).where(Comment.post_id == pid))).all()
        assert len(rows) == 2 and sum(r.deleted_at is not None for r in rows) == 1


async def test_duplicate_reports_and_resolution_do_not_change_visibility(writing_client, writing_session_factory, committed_actors):
    a = committed_actors
    post = await published(writing_client, a["author"], anonymous=True)
    pid = post["id"]
    url = f"/api/posts/{pid}/reports"
    results = await race(*[writing_client.post(url, headers=auth(a["peer"]), json={"category": "OTHER", "details": "Original explanation"}) for _ in range(4)])
    assert all(r.status_code == 200 for r in results)
    receipts = [r.json() for r in results]
    assert all(r == receipts[0] for r in receipts)
    rid = receipts[0]["report_id"]
    resolve = f"/api/admin/writing/reports/{rid}/resolve"
    response = await writing_client.post(resolve, headers=auth(a["admin"]), json={"resolution": "NO_ACTION", **REASON})
    assert response.status_code == 200 and response.json()["status"] == "RESOLVED"
    duplicate = await writing_client.post(url, headers=auth(a["peer"]), json={"category": "SPAM", "details": "Cannot overwrite original"})
    assert duplicate.status_code == 200 and duplicate.json() == {"report_id": rid, "status": "RESOLVED"}
    assert (await writing_client.post(resolve, headers=auth(a["admin"]), json={"resolution": "NO_ACTION", **REASON})).status_code == 200
    assert (await writing_client.post(resolve, headers=auth(a["admin"]), json={"resolution": "ACTION_TAKEN", **REASON})).status_code == 409
    assert (await writing_client.get(f"/api/posts/{pid}", headers=auth(a["peer"]))).status_code == 200
    async with writing_session_factory() as verify:
        rows = (await verify.exec(select(Report).where(Report.post_id == pid))).all()
        assert len(rows) == 1 and rows[0].details == "Original explanation" and rows[0].category == "OTHER"
        row = await verify.get(Post, pid)
        assert row.hidden_at is row.deleted_at is None
        audits = (await verify.exec(select(AdminAuditLog).where(AdminAuditLog.target_type == "REPORT", AdminAuditLog.target_id == rid))).all()
        assert len(audits) == 1 and audits[0].action == "RESOLVE_REPORT"


@pytest.mark.parametrize("action", ["post-hide", "comment-hide", "resolve"])
async def test_audit_commit_failure_rolls_back_domain_state(writing_client, writing_session_factory, committed_actors, monkeypatch, action):
    a = committed_actors
    post = await published(writing_client, a["author"])
    pid = post["id"]
    root = await comment(writing_client, a["peer"], pid)
    report = await writing_client.post(f"/api/posts/{pid}/reports", headers=auth(a["peer"]), json={"category": "OTHER"})
    rid = report.json()["report_id"]
    url, body = {
        "post-hide": (f"/api/admin/posts/{pid}/hide", REASON),
        "comment-hide": (f"/api/admin/posts/{pid}/comments/{root['id']}/hide", REASON),
        "resolve": (f"/api/admin/writing/reports/{rid}/resolve", {"resolution": "ACTION_TAKEN", **REASON}),
    }[action]

    async def fail_commit(session):
        raise SQLAlchemyError("Q1 injected commit failure")

    with monkeypatch.context() as fault:
        fault.setattr(AsyncSession, "commit", fail_commit)
        response = await writing_client.post(url, headers=auth(a["admin"]), json=body)
    assert response.status_code == 500 and response.json()["details"]["code"] == "WRITING_INTERNAL_ERROR"
    async with writing_session_factory() as verify:
        row = await verify.get(Post, pid)
        assert row.hidden_at is None and row.comment_count == 1
        assert (await verify.get(Comment, root["id"])).admin_hidden_at is None
        assert (await verify.get(Report, rid)).status == "OPEN"
        audits = (await verify.exec(select(AdminAuditLog).where(
            ((AdminAuditLog.target_type == "POST") & (AdminAuditLog.target_id == pid)) |
            ((AdminAuditLog.target_type == "COMMENT") & (AdminAuditLog.target_id == root["id"])) |
            ((AdminAuditLog.target_type == "REPORT") & (AdminAuditLog.target_id == rid))))).all()
        assert audits == []


async def test_published_edit_idor_and_admin_student_mutation_exclusion(writing_client, writing_session_factory, committed_actors):
    a = committed_actors
    post = await published(writing_client, a["author"])
    pid = post["id"]
    base = f"/api/posts/{pid}"
    for label in ("peer", "president"):
        for method, path, body in (("GET", f"/api/me/posts/{pid}", None),
                                   ("PATCH", base, {"expected_version": post["version"], "body": "Stolen content. " * 50}),
                                   ("DELETE", base, None)):
            response = await writing_client.request(method, path, headers=auth(a[label]), **({"json": body} if body else {}))
            assert response.status_code == 404
    for method, path, body in (("POST", "/api/posts", {}), ("PATCH", base, {"expected_version": 2, "body": "Admin edit. " * 50}),
                              ("DELETE", base, None), ("POST", base + "/likes", {}),
                              ("POST", base + "/comments", {"body": "An admin cannot write comments. " * 3}),
                              ("POST", "/api/collections", {"name": "Admin collection"})):
        response = await writing_client.request(method, path, headers=auth(a["admin"]), **({"json": body} if body is not None else {}))
        assert response.status_code == 403, (method, path, response.text)
    immutable = await writing_client.patch(base, headers=auth(a["author"]), json={"expected_version": 2, "is_anonymous": False})
    assert immutable.status_code == 409 and immutable.json()["details"]["code"] == "PUBLISHED_METADATA_IMMUTABLE"
    changed = await writing_client.patch(base, headers=auth(a["author"]), json={"expected_version": 2, "body": "Revised publication. " * 50})
    assert changed.status_code == 200 and changed.json()["version"] == 3 and changed.json()["edited_at"]
    stale = await writing_client.patch(base, headers=auth(a["author"]), json={"expected_version": 2, "body": "Stale revision. " * 50})
    assert stale.status_code == 409 and stale.json()["details"]["code"] == "STALE_WRITE"
    async with writing_session_factory() as verify:
        row = await verify.get(Post, pid)
        assert row.body == ("Revised publication. " * 50).strip() and row.version == 3
        assert row.published_at.isoformat().replace("+00:00", "Z") == post["published_at"]
        assert row.deleted_at is None and row.like_count == 0 and row.comment_count == 0
