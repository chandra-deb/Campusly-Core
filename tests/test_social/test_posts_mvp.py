"""Integration tests for social module MVP endpoints."""

from datetime import datetime, timezone
import uuid

from sqlmodel import select

from app.core.security import create_access_token
from app.models.activity_registration import ActivityRegistration
from app.models.enums import ActivityStatus, MediaStatus, PostStatus, PostType, RegistrationStatus
from app.models.media_asset import MediaAsset
from app.models.post_comment import PostComment
from app.models.post import Post
from app.models.registration_track import RegistrationTrack
from tests.factories import create_activity, create_student


async def test_student_blog_lifecycle_and_feed(
    client,
    student_user,
    student_token,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "My Reflection",
            "summary": "What I learned",
            "content": "This activity helped me learn team communication and planning.",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    created = create_response.json()
    post_id = created["id"]

    assert created["status"] == PostStatus.DRAFT.value
    assert created["post_type"] == PostType.BLOG.value

    publish_response = await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert publish_response.status_code == 200, publish_response.json()
    published = publish_response.json()
    assert published["status"] == PostStatus.PUBLISHED.value

    feed_response = await client.get(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert feed_response.status_code == 200, feed_response.json()
    feed = feed_response.json()

    assert feed["total"] >= 1
    assert feed["skip"] == 0
    assert feed["limit"] == 20
    assert "next_cursor" in feed
    assert isinstance(feed["has_next"], bool)
    assert any(item["id"] == post_id for item in feed["items"])


async def test_campus_feed_uses_cursor_pagination(
    client,
    db_session,
    student_user,
    student_token,
):
    older_post = Post(
        author_user_id=student_user.id,
        updated_by_user_id=student_user.id,
        post_type=PostType.BLOG,
        title="Older Cursor Post",
        summary="Older Cursor Post",
        content="Older post for cursor pagination.",
        status=PostStatus.PUBLISHED,
        published_at=datetime(2026, 4, 19, 9, 0, tzinfo=timezone.utc),
    )
    newer_post = Post(
        author_user_id=student_user.id,
        updated_by_user_id=student_user.id,
        post_type=PostType.BLOG,
        title="Newer Cursor Post",
        summary="Newer Cursor Post",
        content="Newer post for cursor pagination.",
        status=PostStatus.PUBLISHED,
        published_at=datetime(2026, 4, 19, 10, 0, tzinfo=timezone.utc),
    )
    db_session.add(older_post)
    db_session.add(newer_post)
    await db_session.commit()

    first_page = await client.get(
        "/api/posts?limit=1",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert first_page.status_code == 200, first_page.json()
    first_payload = first_page.json()
    assert first_payload["has_next"] is True
    assert first_payload["next_cursor"] is not None
    assert [item["id"] for item in first_payload["items"]] == [newer_post.id]

    second_page = await client.get(
        f"/api/posts?limit=1&cursor={first_payload['next_cursor']}",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert second_page.status_code == 200, second_page.json()
    second_payload = second_page.json()
    assert [item["id"] for item in second_payload["items"]] == [older_post.id]


async def test_org_post_requires_president_or_admin(
    client,
    student_token,
    test_organization,
):
    response = await client.post(
        f"/api/organizations/{test_organization.id}/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "NOTICE",
            "title": "Official Notice",
            "content": "Please check updated event logistics.",
        },
    )

    assert response.status_code == 403, response.json()


async def test_like_is_idempotent(
    client,
    db_session,
    student_user,
    student_token,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Like Target",
            "content": "This is a post to validate like idempotency behavior.",
        },
    )
    post_id = create_response.json()["id"]

    await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    another_student = await create_student(
        db_session,
        email="second_student@test.com",
        name="Second Student",
    )
    second_token = create_access_token(
        {
            "sub": another_student.user_id,
            "student_id": another_student.id,
        }
    )

    like_first = await client.post(
        f"/api/posts/{post_id}/likes",
        headers={"Authorization": f"Bearer {second_token}"},
    )
    assert like_first.status_code == 200, like_first.json()
    assert like_first.json()["like_count"] == 1

    like_second = await client.post(
        f"/api/posts/{post_id}/likes",
        headers={"Authorization": f"Bearer {second_token}"},
    )
    assert like_second.status_code == 200, like_second.json()
    assert like_second.json()["like_count"] == 1


async def test_activity_tag_requires_registered_or_attended_student(
    client,
    db_session,
    student_user,
    student_token,
    test_organization,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Tagged Story",
            "content": "I want to connect this post to an activity.",
        },
    )
    post_id = create_response.json()["id"]

    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=test_organization.created_by,
        status=ActivityStatus.PUBLISHED,
    )

    denied = await client.post(
        f"/api/posts/{post_id}/activity-tags",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"activity_id": activity.id},
    )
    assert denied.status_code == 403, denied.json()

    track_stmt = select(RegistrationTrack).where(RegistrationTrack.activity_id == activity.id)
    track_result = await db_session.exec(track_stmt)
    track = track_result.first()
    assert track is not None

    registration = ActivityRegistration(
        student_id=student_user.student.id,
        activity_id=activity.id,
        track_id=track.id,
        status=RegistrationStatus.REGISTERED,
        registered_at=datetime.now(timezone.utc),
    )
    db_session.add(registration)
    await db_session.flush()

    allowed = await client.post(
        f"/api/posts/{post_id}/activity-tags",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"activity_id": activity.id},
    )
    assert allowed.status_code == 204

    publish_response = await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert publish_response.status_code == 200, publish_response.json()

    activity_feed = await client.get(
        f"/api/activities/{activity.id}/posts",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert activity_feed.status_code == 200, activity_feed.json()
    assert any(item["id"] == post_id for item in activity_feed.json()["items"])


async def test_student_can_create_moment_post_with_media_and_activity_tag(
    client,
    db_session,
    student_user,
    student_token,
    test_organization,
):
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=test_organization.created_by,
        status=ActivityStatus.PUBLISHED,
    )

    track_stmt = select(RegistrationTrack).where(RegistrationTrack.activity_id == activity.id)
    track_result = await db_session.exec(track_stmt)
    track = track_result.first()
    assert track is not None

    registration = ActivityRegistration(
        student_id=student_user.student.id,
        activity_id=activity.id,
        track_id=track.id,
        status=RegistrationStatus.REGISTERED,
        registered_at=datetime.now(timezone.utc),
    )
    db_session.add(registration)

    asset_id = uuid.uuid4()
    media = MediaAsset(
        id=asset_id,
        original_filename="moment.jpg",
        file_size_bytes=1024,
        content_type="image/jpeg",
        bucket_path=f"story-wall/{asset_id}.jpg",
        public_url=f"https://cdn.test/{asset_id}.jpg",
        status=MediaStatus.READY,
        uploaded_by_user_id=student_user.id,
        activity_id=activity.id,
    )
    db_session.add(media)
    await db_session.commit()

    response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "MOMENT",
            "content": "Great event and great team energy!",
            "activity_id": activity.id,
            "media_asset_ids": [str(asset_id)],
        },
    )
    assert response.status_code == 201, response.json()

    payload = response.json()
    assert payload["post_type"] == PostType.MOMENT.value
    assert payload["status"] == PostStatus.PUBLISHED.value
    assert payload["published_at"] is not None
    assert payload["title"] is None
    assert payload["images"] == [f"https://cdn.test/{asset_id}.jpg"]
    assert len(payload["linked_activities"]) == 1
    assert payload["linked_activities"][0]["id"] == activity.id


async def test_post_media_management_endpoints(
    client,
    db_session,
    student_user,
    student_token,
):
    first_asset_id = uuid.uuid4()
    second_asset_id = uuid.uuid4()
    third_asset_id = uuid.uuid4()

    for asset_id in [first_asset_id, second_asset_id, third_asset_id]:
        db_session.add(
            MediaAsset(
                id=asset_id,
                original_filename=f"{asset_id}.jpg",
                file_size_bytes=2048,
                content_type="image/jpeg",
                bucket_path=f"story-wall/{asset_id}.jpg",
                public_url=f"https://cdn.test/{asset_id}.jpg",
                status=MediaStatus.READY,
                uploaded_by_user_id=student_user.id,
            )
        )
    await db_session.commit()

    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Media Managed Post",
            "content": "Testing media management endpoints for post attachments.",
            "media_asset_ids": [str(first_asset_id)],
        },
    )
    assert create_response.status_code == 201, create_response.json()
    post_id = create_response.json()["id"]

    add_response = await client.post(
        f"/api/posts/{post_id}/media-assets",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"media_asset_ids": [str(second_asset_id), str(third_asset_id)]},
    )
    assert add_response.status_code == 200, add_response.json()
    add_payload = add_response.json()
    assert len(add_payload["media_assets"]) == 3

    reorder_response = await client.patch(
        f"/api/posts/{post_id}/media-assets/reorder",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "ordered_media_asset_ids": [
                str(third_asset_id),
                str(first_asset_id),
                str(second_asset_id),
            ]
        },
    )
    assert reorder_response.status_code == 200, reorder_response.json()
    reorder_payload = reorder_response.json()
    assert reorder_payload["media_assets"][0]["asset_id"] == str(third_asset_id)

    remove_response = await client.delete(
        f"/api/posts/{post_id}/media-assets/{second_asset_id}",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert remove_response.status_code == 200, remove_response.json()
    remove_payload = remove_response.json()
    assert [m["asset_id"] for m in remove_payload["media_assets"]] == [
        str(third_asset_id),
        str(first_asset_id),
    ]


async def test_post_comments_flow_and_detail_shape(
    client,
    db_session,
    student_token,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Comment Target",
            "content": "This post is used to validate one-level comments on post detail.",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    post_id = create_response.json()["id"]

    publish_response = await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert publish_response.status_code == 200, publish_response.json()
    assert publish_response.json()["comment_count"] == 0

    first_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": " First comment on the post. "},
    )
    assert first_comment.status_code == 201, first_comment.json()

    second_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "Second comment on the post."},
    )
    assert second_comment.status_code == 201, second_comment.json()

    first_payload = first_comment.json()
    second_payload = second_comment.json()
    assert first_payload["content"] == "First comment on the post."
    assert second_payload["content"] == "Second comment on the post."
    assert first_payload["author"]["avatar_url"] is None
    assert second_payload["author"]["avatar_url"] is None

    feed_response = await client.get(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert feed_response.status_code == 200, feed_response.json()
    feed_item = next(item for item in feed_response.json()["items"] if item["id"] == post_id)
    assert feed_item["comment_count"] == 2
    assert "comments" not in feed_item

    detail_response = await client.get(
        f"/api/posts/{post_id}",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert detail_response.status_code == 200, detail_response.json()
    detail_payload = detail_response.json()
    assert detail_payload["comment_count"] == 2
    assert [comment["id"] for comment in detail_payload["comments"]] == [
        second_payload["id"],
        first_payload["id"],
    ]
    assert detail_payload["comments"][0]["author"]["avatar_url"] is None
    assert detail_payload["comments"][1]["author"]["avatar_url"] is None

    list_response = await client.get(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert list_response.status_code == 200, list_response.json()
    assert [comment["id"] for comment in list_response.json()] == [
        second_payload["id"],
        first_payload["id"],
    ]
    assert list_response.json()[0]["author"]["avatar_url"] is None
    assert list_response.json()[1]["author"]["avatar_url"] is None


async def test_post_comment_validation_and_publish_state_guards(
    client,
    student_token,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Draft Comment Guard",
            "content": "This post stays draft to validate comment creation restrictions.",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    post_id = create_response.json()["id"]

    draft_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "Should not be allowed on drafts."},
    )
    assert draft_comment.status_code == 400, draft_comment.json()

    publish_response = await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert publish_response.status_code == 200, publish_response.json()

    blank_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "   "},
    )
    assert blank_comment.status_code == 422, blank_comment.json()

    long_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "x" * 1001},
    )
    assert long_comment.status_code == 422, long_comment.json()

    archive_response = await client.post(
        f"/api/posts/{post_id}/archive",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert archive_response.status_code == 200, archive_response.json()

    archived_comment = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "Should not be allowed on archived posts."},
    )
    assert archived_comment.status_code == 400, archived_comment.json()


async def test_comment_permissions_and_admin_override(
    client,
    db_session,
    student_user,
    student_token,
    admin_token,
):
    create_response = await client.post(
        "/api/posts",
        headers={"Authorization": f"Bearer {student_token}"},
        json={
            "post_type": "BLOG",
            "title": "Moderation Target",
            "content": "This post is used to validate comment ownership and admin moderation.",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    post_id = create_response.json()["id"]

    publish_response = await client.post(
        f"/api/posts/{post_id}/publish",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert publish_response.status_code == 200, publish_response.json()

    another_student = await create_student(
        db_session,
        email="commenter@test.com",
        name="Commenter Student",
    )
    second_token = create_access_token(
        {
            "sub": another_student.user_id,
            "student_id": another_student.id,
        }
    )

    comment_response = await client.post(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {second_token}"},
        json={"content": "Original comment from another student."},
    )
    assert comment_response.status_code == 201, comment_response.json()
    comment_id = comment_response.json()["id"]

    forbidden_update = await client.patch(
        f"/api/posts/{post_id}/comments/{comment_id}",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"content": "Attempted owner moderation should fail."},
    )
    assert forbidden_update.status_code == 403, forbidden_update.json()

    forbidden_delete = await client.delete(
        f"/api/posts/{post_id}/comments/{comment_id}",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert forbidden_delete.status_code == 403, forbidden_delete.json()

    admin_update = await client.patch(
        f"/api/posts/{post_id}/comments/{comment_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"content": "Admin updated this comment."},
    )
    assert admin_update.status_code == 200, admin_update.json()
    assert admin_update.json()["content"] == "Admin updated this comment."

    admin_delete = await client.delete(
        f"/api/posts/{post_id}/comments/{comment_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_delete.status_code == 204

    list_response = await client.get(
        f"/api/posts/{post_id}/comments",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert list_response.status_code == 200, list_response.json()
    assert list_response.json() == []


async def test_deleting_post_cascades_comments(
    db_session,
    student_user,
):
    post = Post(
        author_user_id=student_user.id,
        updated_by_user_id=student_user.id,
        post_type=PostType.BLOG,
        title="Cascade Target",
        summary="Cascade Target",
        content="This post validates DB cascade behavior for comments.",
        status=PostStatus.PUBLISHED,
        published_at=datetime.now(timezone.utc),
    )
    db_session.add(post)
    await db_session.flush()

    assert post.id is not None
    comment = PostComment(
        post_id=post.id,
        author_user_id=student_user.id,
        content="Cascade me.",
    )
    db_session.add(comment)
    await db_session.commit()

    await db_session.delete(post)
    await db_session.commit()

    remaining = await db_session.get(PostComment, comment.id)
    assert remaining is None
