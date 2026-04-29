import pytest
from sqlmodel import select

from app.core.security import create_access_token
from app.models.competition import CompetitionProfile, CompetitionResult
from app.models.enums import ActivityType, PlatformType
from tests.factories import create_activity, create_registration, create_student


pytestmark = pytest.mark.asyncio


async def test_import_results_maps_only_registered_activity_participants(client, db_session):
    activity = await create_activity(
        db_session,
        activity_type=ActivityType.COMPETITION,
    )
    activity.required_platform_for_competition = PlatformType.HACKERRANK

    registered_student = await create_student(db_session, name="Registered Student")
    non_participant = await create_student(db_session, name="Non Participant")
    await create_registration(
        db_session,
        student=registered_student,
        activity=activity,
    )

    db_session.add_all([
        CompetitionProfile(
            student_id=registered_student.id,
            platform=PlatformType.HACKERRANK,
            handle="registered_handle",
        ),
        CompetitionProfile(
            student_id=non_participant.id,
            platform=PlatformType.HACKERRANK,
            handle="non_participant_handle",
        ),
    ])
    await db_session.flush()

    token = create_access_token({"sub": activity.created_by})
    response = await client.post(
        "/api/competitions/import-results",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "activity_id": activity.id,
            "platform": "HACKERRANK",
            "results": [
                {
                    "rank": 1,
                    "score": 100,
                    "time_taken": 2450,
                    "index": 0,
                    "hacker": "registered_handle",
                    "avatar": None,
                    "timestamp": 1777382400,
                },
                {
                    "rank": 2,
                    "score": 90,
                    "time_taken": 2600,
                    "index": 1,
                    "hacker": "non_participant_handle",
                    "avatar": None,
                    "timestamp": 1777382400,
                },
            ],
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "total_imported": 1,
        "unmatched_handles": ["non_participant_handle"],
    }

    results = (await db_session.exec(select(CompetitionResult))).all()
    assert len(results) == 1
    assert results[0].student_id == registered_student.id
    assert results[0].handle == "registered_handle"
