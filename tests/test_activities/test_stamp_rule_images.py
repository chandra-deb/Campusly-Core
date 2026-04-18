from datetime import datetime, timedelta, timezone
import uuid

from app.core.security import create_access_token
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.activity_session import ActivitySession
from app.models.enums import ActivityStatus, MediaStatus, SessionStatus, StampRuleType
from app.models.media_asset import MediaAsset
from tests.factories import (
    assign_president,
    create_activity,
    create_admin,
    create_draft_activity,
    create_organization,
    create_registration,
    create_student,
)


async def _create_president_context(db_session):
    admin = await create_admin(db_session)
    org = await create_organization(db_session, admin_user=admin)
    president = await create_student(db_session, name="Stamp President")
    await assign_president(db_session, student=president, organization=org)
    token = create_access_token({"sub": president.user.id, "student_id": president.id})
    return org, president, token


async def _add_session(db_session, activity_id: int) -> ActivitySession:
    start = datetime.now(timezone.utc) + timedelta(days=10)
    session = ActivitySession(
        activity_id=activity_id,
        session_number=1,
        session_date=start.date(),
        location="Hall A",
        start_time=start,
        end_time=start + timedelta(hours=2),
        status=SessionStatus.SCHEDULED,
    )
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)
    return session


def _build_media_asset(
    *,
    uploader_id: str,
    organization_id: int,
    activity_id: int | None = None,
    status: MediaStatus = MediaStatus.READY,
    content_type: str = "image/png",
) -> MediaAsset:
    asset_id = uuid.uuid4()
    suffix = "png" if content_type.startswith("image/") else "txt"
    return MediaAsset(
        id=asset_id,
        original_filename=f"stamp-{asset_id}.{suffix}",
        file_size_bytes=2048,
        content_type=content_type,
        bucket_path=f"organizations/{organization_id}/assets/{asset_id}.{suffix}",
        public_url=f"https://cdn.test/{asset_id}.{suffix}",
        status=status,
        uploaded_by_user_id=uploader_id,
        organization_id=organization_id,
        activity_id=activity_id,
    )


async def test_create_stamp_rule_with_valid_image_asset(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    db_session.add(asset)
    await db_session.commit()

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Perfect Attendance",
            "description": "Attend every session",
            "stamp_image_asset_id": str(asset.id),
        },
    )

    assert response.status_code == 201, response.json()
    data = response.json()
    assert data["name"] == "Perfect Attendance"
    assert data["stamp_image_asset_id"] == str(asset.id)
    assert data["stamp_image_url"] == asset.public_url


async def test_create_stamp_rule_without_image_asset(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "No Image Rule",
            "description": "Still valid without a custom stamp image",
        },
    )

    assert response.status_code == 201, response.json()
    data = response.json()
    assert data["stamp_image_asset_id"] is None
    assert data["stamp_image_url"] is None


async def test_update_stamp_rule_can_attach_replace_and_clear_image(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    first_asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    second_asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    db_session.add(first_asset)
    db_session.add(second_asset)
    await db_session.commit()

    create_response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Mutable Image Rule",
            "description": "Can change image while draft",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    rule_id = create_response.json()["id"]

    attach_response = await client.patch(
        f"/api/activities/{activity.id}/stamp-rules/{rule_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"stamp_image_asset_id": str(first_asset.id)},
    )
    assert attach_response.status_code == 200, attach_response.json()
    assert attach_response.json()["stamp_image_url"] == first_asset.public_url

    replace_response = await client.patch(
        f"/api/activities/{activity.id}/stamp-rules/{rule_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"stamp_image_asset_id": str(second_asset.id)},
    )
    assert replace_response.status_code == 200, replace_response.json()
    assert replace_response.json()["stamp_image_asset_id"] == str(second_asset.id)
    assert replace_response.json()["stamp_image_url"] == second_asset.public_url

    clear_response = await client.patch(
        f"/api/activities/{activity.id}/stamp-rules/{rule_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"stamp_image_asset_id": None},
    )
    assert clear_response.status_code == 200, clear_response.json()
    assert clear_response.json()["stamp_image_asset_id"] is None
    assert clear_response.json()["stamp_image_url"] is None


async def test_update_stamp_rule_can_edit_rule_definition_while_draft(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)

    first_start = datetime.now(timezone.utc) + timedelta(days=10)
    second_start = first_start + timedelta(days=1)
    db_session.add(
        ActivitySession(
            activity_id=activity.id,
            session_number=1,
            session_date=first_start.date(),
            location="Hall A",
            start_time=first_start,
            end_time=first_start + timedelta(hours=2),
            status=SessionStatus.SCHEDULED,
        )
    )
    db_session.add(
        ActivitySession(
            activity_id=activity.id,
            session_number=2,
            session_date=second_start.date(),
            location="Hall B",
            start_time=second_start,
            end_time=second_start + timedelta(hours=2),
            status=SessionStatus.SCHEDULED,
        )
    )
    await db_session.commit()

    create_response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Draft Rule",
            "description": "Initial version",
        },
    )
    assert create_response.status_code == 201, create_response.json()
    rule_id = create_response.json()["id"]

    update_response = await client.patch(
        f"/api/activities/{activity.id}/stamp-rules/{rule_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "SESSION_RANGE",
            "name": "Weekend 1 Completion",
            "description": "Attend either day",
            "required_sessions": 1,
            "from_session_number": 1,
            "to_session_number": 2,
        },
    )
    assert update_response.status_code == 200, update_response.json()

    data = update_response.json()
    assert data["rule_type"] == "SESSION_RANGE"
    assert data["name"] == "Weekend 1 Completion"
    assert data["description"] == "Attend either day"
    assert data["required_sessions"] == 1
    assert data["from_session_number"] == 1
    assert data["to_session_number"] == 2


async def test_student_progress_includes_stamp_image_fields(
    client,
    db_session,
):
    org, president, _ = await _create_president_context(db_session)
    student = await create_student(db_session, name="Progress Student")
    student_token = create_access_token({"sub": student.user.id, "student_id": student.id})
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    session_record = await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    db_session.add(asset)
    await db_session.commit()

    from app.models.stamp_rule import StampRule

    stamp_rule = StampRule(
        activity_id=activity.id,
        rule_type=StampRuleType.ALL_SESSIONS,
        name="Progress Image Rule",
        description="Shown in progress",
        display_order=1,
        stamp_image_asset_id=asset.id,
    )
    stamp_rule.stamp_image_asset = asset
    db_session.add(stamp_rule)
    await db_session.flush()

    window_start = datetime.now(timezone.utc) + timedelta(days=9)
    window = AttendanceWindow(
        session_id=session_record.id,
        window_number=1,
        qr_token="progress-window-token",
        opens_at=window_start,
        closes_at=window_start + timedelta(minutes=30),
    )
    db_session.add(window)
    await db_session.flush()

    await create_registration(db_session, student=student, activity=activity)

    db_session.add(
        AttendanceCheck(
            window_id=window.id,
            student_id=student.id,
        )
    )

    activity.status = ActivityStatus.PUBLISHED
    db_session.add(activity)
    await db_session.commit()

    response = await client.get(
        f"/api/activities/{activity.id}/progress",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200, response.json()
    rules = response.json()["stamp_status"]["rules"]
    assert len(rules) == 1
    assert rules[0]["stamp_image_asset_id"] == str(asset.id)
    assert rules[0]["stamp_image_url"] == asset.public_url


async def test_create_stamp_rule_rejects_non_ready_asset(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
        status=MediaStatus.PENDING,
    )
    db_session.add(asset)
    await db_session.commit()

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Pending Asset Rule",
            "stamp_image_asset_id": str(asset.id),
        },
    )

    assert response.status_code == 400, response.json()
    assert "must be READY" in response.json()["message"]


async def test_create_stamp_rule_rejects_non_image_asset(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
        content_type="text/plain",
    )
    db_session.add(asset)
    await db_session.commit()

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Text Asset Rule",
            "stamp_image_asset_id": str(asset.id),
        },
    )

    assert response.status_code == 400, response.json()
    assert "must be an image" in response.json()["message"]


async def test_create_stamp_rule_rejects_asset_from_another_organization(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    other_admin = await create_admin(db_session, email="other-admin@test.com")
    other_org = await create_organization(db_session, admin_user=other_admin)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    foreign_asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=other_org.id,
        activity_id=None,
    )
    db_session.add(foreign_asset)
    await db_session.commit()

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Foreign Asset Rule",
            "stamp_image_asset_id": str(foreign_asset.id),
        },
    )

    assert response.status_code == 400, response.json()
    assert "same organization" in response.json()["message"]


async def test_create_stamp_rule_rejects_asset_tied_to_another_activity(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    other_activity = await create_draft_activity(
        db_session,
        org=org,
        created_by=president.user.id,
        title="Other Activity",
    )
    await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=other_activity.id,
    )
    db_session.add(asset)
    await db_session.commit()

    response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Other Activity Asset Rule",
            "stamp_image_asset_id": str(asset.id),
        },
    )

    assert response.status_code == 400, response.json()
    assert "another activity" in response.json()["message"]


async def test_update_stamp_rule_rejects_changes_after_publish(
    client,
    db_session,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_activity(
        db_session,
        org=org,
        created_by=president.user.id,
        status=ActivityStatus.PUBLISHED,
    )
    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    db_session.add(asset)
    await db_session.flush()

    from app.models.stamp_rule import StampRule

    stamp_rule = StampRule(
        activity_id=activity.id,
        rule_type="ALL_SESSIONS",
        name="Published Rule",
        description="Cannot change after publish",
        display_order=1,
    )
    db_session.add(stamp_rule)
    await db_session.commit()
    await db_session.refresh(stamp_rule)

    response = await client.patch(
        f"/api/activities/{activity.id}/stamp-rules/{stamp_rule.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"stamp_image_asset_id": str(asset.id)},
    )

    assert response.status_code == 400, response.json()
    assert "Only DRAFT activities can be modified" in response.json()["message"]


async def test_activity_detail_and_warmed_cache_include_stamp_image_url(
    client,
    db_session,
    fake_redis,
):
    org, president, token = await _create_president_context(db_session)
    activity = await create_draft_activity(db_session, org=org, created_by=president.user.id)
    await _add_session(db_session, activity.id)

    asset = _build_media_asset(
        uploader_id=president.user.id,
        organization_id=org.id,
        activity_id=activity.id,
    )
    db_session.add(asset)
    await db_session.commit()

    create_response = await client.post(
        f"/api/activities/{activity.id}/stamp-rules",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rule_type": "ALL_SESSIONS",
            "name": "Detail Rule",
            "stamp_image_asset_id": str(asset.id),
        },
    )
    assert create_response.status_code == 201, create_response.json()

    detail_response = await client.get(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert detail_response.status_code == 200, detail_response.json()
    detail_rule = detail_response.json()["stamp_rules"][0]
    assert detail_rule["stamp_image_asset_id"] == str(asset.id)
    assert detail_rule["stamp_image_url"] == asset.public_url

    from app.services.activity_service import ActivityService

    await ActivityService.warm_activity_cache(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
    )

    cached_details = await fake_redis.get(f"activity:{activity.id}:details")
    assert cached_details is not None

    import json

    payload = json.loads(cached_details)
    cached_rule = payload["stamp_rules"][0]
    assert cached_rule["stamp_image_asset_id"] == str(asset.id)
    assert cached_rule["stamp_image_url"] == asset.public_url
