from datetime import datetime, timedelta, timezone

from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import AttendanceMode, PostStatus, PostType
from app.models.post import Post
from app.models.session_volunteer import SessionVolunteer
from tests.factories import create_activity, create_registration


async def test_student_home_returns_banner_volunteer_and_feed(
    client,
    db_session,
    student_user,
    student_token,
    test_organization,
    admin_user,
):
    now = datetime.now(timezone.utc)

    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Campus Cleanup Drive",
    )
    registration = await create_registration(
        db_session,
        student=student_user.student,
        activity=activity,
    )

    live_session = ActivitySession(
        activity_id=activity.id,
        session_number=1,
        title="Morning Shift",
        session_date=now.date(),
        location="North Gate",
        start_time=now - timedelta(minutes=30),
        end_time=now + timedelta(minutes=90),
    )
    upcoming_session = ActivitySession(
        activity_id=activity.id,
        session_number=2,
        title="Later Shift",
        session_date=(now + timedelta(days=1)).date(),
        location="South Gate",
        start_time=now + timedelta(days=1),
        end_time=now + timedelta(days=1, hours=2),
    )
    db_session.add(live_session)
    db_session.add(upcoming_session)
    await db_session.flush()

    volunteer_assignment = SessionVolunteer(
        session_id=live_session.id,
        student_id=student_user.student.id,
        is_active=True,
        is_on_shift=False,
    )
    db_session.add(volunteer_assignment)
    db_session.add(
        AttendanceWindow(
            session_id=live_session.id,
            window_number=1,
            qr_token="volunteer-home-window",
            opens_at=now - timedelta(minutes=15),
            closes_at=now + timedelta(minutes=15),
            is_active=True,
            attendance_mode=AttendanceMode.VOLUNTEER,
        )
    )

    db_session.add(
        Post(
            author_user_id=student_user.id,
            updated_by_user_id=student_user.id,
            post_type=PostType.BLOG,
            title="Campus Story",
            summary="Campus Story",
            content="A published post for the student home feed preview.",
            status=PostStatus.PUBLISHED,
            published_at=now,
        )
    )
    await db_session.commit()

    response = await client.get(
        "/api/me/home",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert response.status_code == 200, response.json()
    payload = response.json()

    assert payload["generated_at"] is not None
    assert payload["banner"]["activity_id"] == activity.id
    assert payload["banner"]["registration_id"] == registration.id
    assert payload["banner"]["title"] == "Campus Cleanup Drive"
    assert payload["banner"]["session"]["id"] == live_session.id
    assert payload["banner"]["session"]["location"] == "North Gate"
    assert payload["banner"]["participant_summary"]["participant_count"] == 1

    assert payload["volunteer_window"]["status"] == "ready"
    assert payload["volunteer_window"]["session_id"] == live_session.id
    assert payload["volunteer_window"]["activity_title"] == "Campus Cleanup Drive"

    assert payload["feed_preview"]["limit"] == 10
    assert isinstance(payload["feed_preview"]["has_next"], bool)
    assert len(payload["feed_preview"]["items"]) == 1


async def test_student_home_returns_null_banner_when_no_live_or_upcoming_registration(
    client,
    db_session,
    student_user,
    student_token,
    test_organization,
    admin_user,
):
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Past Activity",
    )
    await create_registration(
        db_session,
        student=student_user.student,
        activity=activity,
    )
    db_session.add(
        ActivitySession(
            activity_id=activity.id,
            session_number=1,
            title="Finished Session",
            session_date=(now - timedelta(days=2)).date(),
            location="Old Hall",
            start_time=now - timedelta(days=2, hours=2),
            end_time=now - timedelta(days=2),
        )
    )
    await db_session.commit()

    response = await client.get(
        "/api/me/home",
        headers={"Authorization": f"Bearer {student_token}"},
    )
    assert response.status_code == 200, response.json()
    payload = response.json()

    assert payload["banner"] is None
    assert payload["volunteer_window"]["status"] == "none"
    assert payload["feed_preview"]["items"] == []
    assert payload["feed_preview"]["has_next"] is False
    assert payload["feed_preview"]["next_cursor"] is None
