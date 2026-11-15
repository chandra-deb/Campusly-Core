"""B1 keyset ordering, public privacy and joined visibility."""
import base64
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import func
from sqlmodel import select

from app.models.writing import Collection, Post, PostRead
from app.services.writing import posts
from tests.test_writing.test_posts import b1_client, bearer, new_draft, publish  # noqa: F401


async def seed_posts(session, student_id, *, count=5):
    # Different UTC dates satisfy the unconditional daily-slot constraint.
    now = datetime.now(timezone.utc)
    rows = [Post(student_id=student_id, body="文" * 500,
                 status="PUBLISHED", published_at=now - timedelta(days=i + 1),
                 published_date=(now - timedelta(days=i + 1)).date()) for i in range(count)]
    session.add_all(rows)
    await session.flush()
    return rows


async def test_feed_and_detail_anonymous_mask_even_owner_admin(b1_client, student_token, admin_token, student_profile, db_session):
    draft = await new_draft(b1_client, student_token, body="<b>literal</b>" + "a" * 500, is_anonymous=True)
    assert (await publish(b1_client, student_token, draft)).status_code == 200
    for token in (student_token, admin_token):
        feed = await b1_client.get("/api/posts", headers=bearer(token))
        item = feed.json()["items"][0]
        assert item["author"] is None and item["activities"] == []
        assert "student_id" not in json.dumps(item) and "user_id" not in json.dumps(item)
        detail = await b1_client.get(f"/api/posts/{draft['id']}", headers=bearer(token))
        assert detail.status_code == 200 and detail.json()["author"] is None
        assert detail.json()["body"].startswith("<b>literal</b>")
        assert detail.json()["read_threshold_seconds"] == 16
        assert detail.headers["cache-control"] == "private, no-store"
    profile = await b1_client.get(f"/api/students/{student_profile.id}/writing-profile", headers=bearer(student_token))
    assert profile.status_code == 200 and profile.json()["published_post_count"] == 0
    named = await b1_client.get(f"/api/students/{student_profile.id}/posts", headers=bearer(student_token))
    assert named.json() == {"items": [], "has_more": False, "next_cursor": None}
    own = await b1_client.get("/api/me/posts?status=PUBLISHED", headers=bearer(student_token))
    assert [p["id"] for p in own.json()["items"]] == [draft["id"]]
    assert (await db_session.exec(select(func.count()).select_from(PostRead))).one() == 0
    assert (await db_session.get(Post, draft["id"])).read_count == 0


async def test_admin_with_historical_student_row_has_no_student_viewer_permissions(
    b1_client, admin_token, admin_user, db_session,
):
    from app.models.enums import Department
    from app.models.student import Student
    from app.models.writing import PostLike

    historical = Student(user_id=admin_user.id, student_id="B1-HISTORICAL-ADMIN",
                         department=Department.CST, year=2)
    db_session.add(historical)
    await db_session.flush()
    row = (await seed_posts(db_session, historical.id, count=1))[0]
    db_session.add(PostLike(post_id=row.id, student_id=historical.id))
    row.like_count = 1
    await db_session.flush()
    expected = {"has_liked": False, "can_edit": False, "can_delete": False, "can_hide_comments": False}
    detail = await b1_client.get(f"/api/posts/{row.id}", headers=bearer(admin_token))
    assert detail.status_code == 200, detail.text
    assert detail.json()["viewer"] == expected
    feed = await b1_client.get("/api/posts", headers=bearer(admin_token))
    assert feed.status_code == 200, feed.text
    assert feed.json()["items"][0]["viewer"] == expected
    assert (await db_session.get(Post, row.id)).like_count == 1
    assert (await db_session.exec(select(func.count()).select_from(PostLike))).one() == 1


async def test_feed_pages_reapply_visibility_after_insert_delete(b1_client, student_token, student_profile, db_session):
    rows = await seed_posts(db_session, student_profile.id)
    headers = bearer(student_token)
    first = (await b1_client.get("/api/posts?limit=2", headers=headers)).json()
    assert [p["id"] for p in first["items"]] == [rows[0].id, rows[1].id]
    assert first["has_more"]
    payload = json.loads(base64.urlsafe_b64decode(first["next_cursor"] + "=" * (-len(first["next_cursor"]) % 4)))
    assert set(payload["key"]) == {"published_at", "post_id"}
    now = datetime.now(timezone.utc)
    new = Post(student_id=student_profile.id, body="a" * 500,
               status="PUBLISHED", published_at=now, published_date=now.date())
    db_session.add(new)
    rows[2].deleted_at = now
    await db_session.flush()
    second = (await b1_client.get("/api/posts", headers=headers, params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert [p["id"] for p in second["items"]] == [rows[3].id, rows[4].id]
    assert second["has_more"] is False and second["next_cursor"] is None
    refreshed = (await b1_client.get("/api/posts?limit=1", headers=headers)).json()
    assert refreshed["items"][0]["id"] == new.id


async def test_timestamp_ties_use_post_id(b1_client, student_token, student_profile, db_session):
    from app.models.student import Student
    from app.models.user import User
    from app.models.enums import UserType, Department

    other = User(id="feed-other", email="feed-other@example.test", name="Other Author", password_hash="unused", user_type=UserType.STUDENT)
    db_session.add(other)
    await db_session.flush()
    student = Student(user_id=other.id, student_id="FEED-OTHER", department=Department.CST, year=1)
    db_session.add(student)
    await db_session.flush()
    timestamp = datetime.now(timezone.utc) - timedelta(days=1)
    rows = [Post(student_id=sid, body="a" * 500, status="PUBLISHED",
                 published_at=timestamp, published_date=timestamp.date()) for sid in (student_profile.id, student.id)]
    db_session.add_all(rows)
    await db_session.flush()
    first = (await b1_client.get("/api/posts?limit=1", headers=bearer(student_token))).json()
    assert first["items"][0]["id"] == rows[1].id
    second = (await b1_client.get("/api/posts", headers=bearer(student_token), params={"limit": 1, "cursor": first["next_cursor"]})).json()
    assert [p["id"] for p in second["items"]] == [rows[0].id]
    assert second["next_cursor"] is None and not second["has_more"]


async def test_profile_counts_visible_named_and_active_collections(b1_client, student_token, student_profile, db_session, admin_user):
    rows = await seed_posts(db_session, student_profile.id)
    now = datetime.now(timezone.utc)
    rows[1].is_anonymous = True
    rows[2].deleted_at = now
    rows[3].hidden_at, rows[3].hidden_by_admin_id, rows[3].hidden_reason = now, admin_user.id, "Private moderation reason"
    db_session.add_all([
        Collection(student_id=student_profile.id, name="Empty", name_key="empty"),
        Collection(student_id=student_profile.id, name="Deleted", name_key="deleted", deleted_at=now),
    ])
    await db_session.flush()
    response = await b1_client.get(f"/api/students/{student_profile.id}/writing-profile", headers=bearer(student_token))
    assert response.json()["published_post_count"] == 2 and response.json()["collection_count"] == 1
    listed = await b1_client.get(f"/api/students/{student_profile.id}/posts?limit=1", headers=bearer(student_token))
    assert listed.json()["items"][0]["id"] == rows[0].id
    second = await b1_client.get(f"/api/students/{student_profile.id}/posts", headers=bearer(student_token), params={"cursor": listed.json()["next_cursor"]})
    assert [p["id"] for p in second.json()["items"]] == [rows[4].id]
    for row in rows[2:4]:
        response = await b1_client.get(f"/api/posts/{row.id}", headers=bearer(student_token))
        assert response.status_code == 404 and "Private moderation reason" not in response.text


@pytest.mark.parametrize("cursor", ["%%%", "", "e30", "A" * 2049])
async def test_bad_feed_cursor_is_400(b1_client, student_token, cursor):
    response = await b1_client.get("/api/posts", headers=bearer(student_token), params={"cursor": cursor})
    assert response.status_code == 400 and response.json()["details"]["code"] == "INVALID_CURSOR"


async def test_owner_pages_and_invalid_filters(b1_client, student_token, student_profile, db_session):
    rows = [await new_draft(b1_client, student_token) for _ in range(3)]
    first = (await b1_client.get("/api/me/posts?limit=2&status=DRAFT", headers=bearer(student_token))).json()
    assert [p["id"] for p in first["items"]] == [rows[2]["id"], rows[1]["id"]]
    second = (await b1_client.get("/api/me/posts", headers=bearer(student_token), params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert [p["id"] for p in second["items"]] == [rows[0]["id"]]
    assert second["next_cursor"] is None and not second["has_more"]
    assert (await b1_client.get("/api/me/posts?status=DELETED", headers=bearer(student_token))).status_code == 400
    for limit in (0, 51):
        assert (await b1_client.get(f"/api/posts?limit={limit}", headers=bearer(student_token))).status_code == 422
    for path in ("/api/students/999999/posts", "/api/students/999999/writing-profile"):
        assert (await b1_client.get(path, headers=bearer(student_token))).status_code == 404
