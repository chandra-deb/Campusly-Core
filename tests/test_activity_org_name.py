"""Activity list exposes organization names for student discovery filters."""
from datetime import datetime, timedelta, timezone

from app.core.security import create_access_token
from app.services.activity_service import ActivityService
from tests.factories import create_activity, create_organization, create_student


def auth(student) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': student.user_id, 'student_id': student.id})}"}


async def test_list_activities_returns_organization_name_and_filters_by_org(
    client, db_session, admin_user,
):
    student = await create_student(db_session)
    robotics = await create_organization(db_session, name="Robotics Club", admin_user=admin_user)
    union = await create_organization(db_session, name="Student Union", admin_user=admin_user)
    activity = await create_activity(db_session, org=robotics, title="Robot Demo")
    await create_activity(db_session, org=union, title="Town Hall")

    response = await client.get("/api/activities", headers=auth(student))
    assert response.status_code == 200, response.text
    by_id = {row["id"]: row for row in response.json()}
    assert by_id[activity.id]["org_id"] == robotics.id
    assert by_id[activity.id]["org_name"] == "Robotics Club"
    assert {row["org_name"] for row in response.json()} == {"Robotics Club", "Student Union"}

    filtered = await client.get(f"/api/activities?org_id={robotics.id}", headers=auth(student))
    assert filtered.status_code == 200, filtered.text
    assert [row["title"] for row in filtered.json()] == ["Robot Demo"]

    detail = await client.get(f"/api/activities/{activity.id}", headers=auth(student))
    assert detail.status_code == 200, detail.text
    assert detail.json()["org_name"] == "Robotics Club"
