from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.services import personal_assistant
from tests.factories import assign_president, create_organization


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_reads_live_presidencies_without_saving_them(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    first = await create_organization(db_session, name="Workshop Society")
    second = await create_organization(db_session, name="Debate Society")
    await create_organization(db_session, name="Unrelated Society")
    await assign_president(db_session, student=student_profile, organization=first)
    second_role = await assign_president(db_session, student=student_profile, organization=second)
    await db_session.commit()
    org_id, actor_id = first.id, student_profile.id

    async def classify(request, actor, org, prompt):
        assert not db_session.in_transaction()
        assert (actor, org) == (actor_id, org_id)
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=org, intent="managed_organizations")

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    path = root + "/conversations/" + conversation.json()["id"]
    payload = {"turn_id": str(uuid4()), "prompt": "Which organizations do I manage?", "campusly": True}
    reply = await client.post(path + "/reply", headers=headers, json=payload)
    assert reply.status_code == 200, reply.text
    assert [(s["label"], s["current"]) for s in reply.json()["sources"]] == [
        ("Debate Society", False), ("Workshop Society", True),
    ]
    assert reply.json()["transient"] is True
    assert reply.headers["cache-control"] == "no-store"
    assert (await client.get(path, headers=headers)).json()["turns"] == []

    second_role.is_active = False
    await db_session.commit()
    reply = await client.post(path + "/reply", headers=headers, json=payload)
    assert [s["label"] for s in reply.json()["sources"]] == ["Workshop Society"]


@pytest.mark.asyncio
async def test_activity_lookup_is_grounded_and_scoped(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    from app.models.activity_session import ActivitySession
    from app.models.enums import ActivityType, SessionStatus
    from tests.factories import create_activity

    home = await create_organization(db_session, name="Sample Science Society")
    foreign = await create_organization(db_session, name="Sample Language Society")
    await assign_president(db_session, student=student_profile, organization=home)
    start = datetime.now(timezone.utc) + timedelta(days=2)
    workshop = await create_activity(db_session, org=home, title="Python Workshop", start_date=start,
                                     activity_type=ActivityType.WORKSHOP)
    workshop_id = workshop.id
    db_session.add(ActivitySession(activity_id=workshop.id, session_number=1, session_date=start.date(),
                                   start_time=start, end_time=start + timedelta(hours=1), location="Room 12"))
    earlier = start - timedelta(days=1)
    db_session.add(ActivitySession(activity_id=workshop.id, session_number=2, session_date=earlier.date(),
                                   start_time=earlier, end_time=earlier + timedelta(hours=1), location="Old Room",
                                   status=SessionStatus.CANCELLED))
    await create_activity(db_session, org=foreign, title="Other Tenant Workshop", start_date=earlier,
                          activity_type=ActivityType.WORKSHOP)
    await create_activity(db_session, org=home, title="No Venue")
    await create_activity(db_session, org=home, title="Ambiguous")
    await create_activity(db_session, org=home, title="Ambiguous")
    await db_session.commit()

    async def classify(request, actor, org, prompt):
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=org, intent="activity_details",
                                               activity="" if prompt == "Next workshop" else prompt)

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{home.id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    url = f"{root}/conversations/{conversation.json()['id']}/reply"

    async def ask(prompt):
        response = await client.post(url, headers=headers,
                                     json={"turn_id": str(uuid4()), "prompt": prompt, "campusly": True})
        assert response.status_code == 200, response.text
        return response.json()

    upcoming = await ask("Next workshop")
    assert upcoming["sources"] == [{"kind": "activity", "id": workshop_id, "label": "Python Workshop"}]
    assert "Published" in upcoming["reply"]
    assert "Venue: Room 12." in upcoming["reply"]
    assert "Old Room" not in upcoming["reply"]
    assert start.strftime("%Y-%m-%d %H:%M UTC") in upcoming["reply"]
    denied = await ask("Other Tenant Workshop")
    assert "could not find" in denied["reply"] and "sources" not in denied
    missing = await ask("No Venue")
    assert "No session or venue is recorded." in missing["reply"]
    ambiguous = await ask("Ambiguous")
    assert "Several activities" in ambiguous["reply"] and "sources" not in ambiguous


@pytest.mark.asyncio
async def test_activity_statistics_use_current_aggregate_states(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from app.models.enums import RegistrationStatus, WaitlistStatus
    from app.services.activity_service import ActivityService
    from tests.factories import create_activity, create_registration, create_student, create_waitlist_entry

    home = await create_organization(db_session)
    away = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=home)
    activity = await create_activity(db_session, org=home, title="Sample Statistics", max_participants=12)
    await create_activity(db_session, org=away, title="Foreign Statistics")
    teams = await create_activity(db_session, org=home, title="Sample Teams", max_participants=None, waitlist_max=None)
    teams.registration_mode, teams.team_size_min, teams.team_size_max = "TEAM", 2, 4
    teams.team_grace_seconds, teams.max_teams = 300, 8
    first = await create_student(db_session)
    second = await create_student(db_session)
    await create_registration(db_session, activity=activity, student=first)
    await create_registration(db_session, activity=activity, student=second, status=RegistrationStatus.WITHDRAWN)
    await create_waitlist_entry(db_session, activity=activity, student=second)
    await create_waitlist_entry(db_session, activity=activity, student=first, status=WaitlistStatus.PROMOTED)
    await db_session.commit()

    expected = (await ActivityService._count_registrations(db_session, activity.id),
                await ActivityService._count_waitlist(db_session, activity.id))
    assert expected == (1, 1)
    activity_id = activity.id

    async def classify(request, actor, org, prompt):
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=org, intent="activity_statistics",
                                               activity=prompt)

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{home.id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    url = f"{root}/conversations/{conversation.json()['id']}/reply"
    for title in ("Sample Statistics", "Sample Teams", "Foreign Statistics"):
        response = await client.post(url, headers=headers,
                                     json={"turn_id": str(uuid4()), "prompt": title, "campusly": True})
        assert response.status_code == 200, response.text
        result = response.json()
        if title == "Sample Statistics":
            assert result["reply"] == "Registered people: 1\nPeople on the waitlist: 1\nCapacity: 12"
            assert result["sources"][0]["id"] == activity_id
        elif title == "Sample Teams":
            assert result["reply"] == "Registered people: 0\nConfirmed teams: 0\nTeams on the waitlist: 0\nTeam capacity: 8"
        else:
            assert "could not find" in result["reply"] and "sources" not in result


@pytest.mark.asyncio
async def test_editable_activity_draft_does_not_create_an_activity(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from sqlalchemy import func
    from sqlmodel import select

    from app.models.activity import Activity

    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    org_id = org.id

    async def classify(request, actor, organization, prompt):
        return personal_assistant.ScopedIntent(
            version=3, actor_id=actor, org_id=organization, intent="activity_draft",
            draft=personal_assistant.ActivityDraft(kind="activity", title="", description="",
                                                   activity_type="WORKSHOP", capacity=""),
        )

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    url = f"{root}/conversations/{conversation.json()['id']}"
    response = await client.post(url + "/reply", headers=headers, json={
        "turn_id": str(uuid4()), "prompt": "Draft an activity", "campusly": True,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["transient"] and result["draft"]["title"] == ""
    assert result["draft"]["activity_type"] == "WORKSHOP"
    assert (await client.get(url, headers=headers)).json()["turns"] == []
    assert (await db_session.exec(select(func.count(Activity.id)).where(Activity.org_id == org_id))).one() == 0


@pytest.mark.asyncio
async def test_notice_draft_uses_current_venue_and_never_publishes(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func
    from sqlmodel import select

    from app.models.activity_session import ActivitySession
    from app.models.chat import ChatMessage
    from tests.factories import create_activity

    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    activity = await create_activity(db_session, org=org, title="Venue Test")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    scheduled = ActivitySession(activity_id=activity.id, session_number=1, session_date=start.date(),
                                start_time=start, end_time=start + timedelta(hours=1), location="Lab 14")
    db_session.add(scheduled)
    await db_session.commit()
    activity_id, org_id = activity.id, org.id

    async def classify(request, actor, organization, prompt):
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=organization,
                                               intent="notice_draft", activity="Venue Test")

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    url = f"{root}/conversations/{conversation.json()['id']}/reply"
    data = {"turn_id": str(uuid4()), "prompt": "Draft a venue-change notice for Venue Test", "campusly": True}
    response = await client.post(url, headers=headers, json=data)
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]
    assert draft["kind"] == "notice" and draft["activity_id"] == activity_id
    assert "Lab 14" in draft["body"] and start.strftime("%Y-%m-%d %H:%M UTC") in draft["body"]
    assert (await db_session.exec(select(func.count()).select_from(ChatMessage))).one() == 0

    scheduled.location = None
    await db_session.commit()
    response = await client.post(url, headers=headers, json=data)
    assert response.status_code == 200
    assert "recorded venue" in response.json()["reply"] and "draft" not in response.json()


@pytest.mark.asyncio
async def test_group_message_proposal_preserves_text_and_excludes_private_commands(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from sqlalchemy import func
    from sqlmodel import select

    from app.models.chat import ChatMessage
    from tests.factories import create_activity

    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    activity = await create_activity(db_session, org=org, title="Synthetic Workshop")
    await db_session.commit()
    activity_id = activity.id

    async def classify(request, actor, organization, prompt):
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=organization,
                                               intent="message_draft", activity="Synthetic Workshop", message=prompt)

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{org.id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    url = f"{root}/conversations/{conversation.json()['id']}/reply"
    text = "Can everyone bring a laptop?"
    reply = await client.post(url, headers=headers,
                              json={"turn_id": str(uuid4()), "prompt": text, "campusly": True})
    assert reply.status_code == 200, reply.text
    assert reply.json()["draft"] == {
        "kind": "message", "activity_id": activity_id, "activity_title": "Synthetic Workshop", "body": text,
    }
    private = await client.post(url, headers=headers, json={
        "turn_id": str(uuid4()), "prompt": "/private Synthetic inquiry", "campusly": True,
    })
    assert "private inquiry composer" in private.json()["reply"]
    assert "draft" not in private.json()
    assert (await db_session.exec(select(func.count(ChatMessage.id)))).one() == 0
