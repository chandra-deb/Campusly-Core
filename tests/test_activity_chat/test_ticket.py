from uuid import uuid4

import pytest
from jose import JWTError, jwt

from app.core.config import settings
from app.models.user import User
from app.services import chat_ticket
from tests.factories import assign_president
from tests.test_activity_chat.test_http import auth, create


async def test_room_admission(client, db_session, student_profile, test_organization, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_SUBSCRIBE_KEY", "synthetic-ticket-secret".ljust(32, "!"))
    actor = auth(student_profile)
    await assign_president(db_session, student=student_profile, organization=test_organization)
    activity = (await create(client, test_organization, actor))["id"]
    path = f"/api/activities/{activity}/discussion"
    issue = path + "/subscription-token"
    assert (await client.post(issue, headers=actor)).status_code == 404
    link = (await client.get(path + "/announcement-link", headers=actor)).json()
    await client.post("/api/discussions/join", headers=actor,
                      json={"token": link["url"].split("token=")[1]})
    ticket = (await client.post(issue, headers=actor)).json()
    chat_ticket.verify(ticket["token"], activity, ticket["room_id"])
    with pytest.raises(JWTError):
        chat_ticket.verify(ticket["token"], activity, uuid4())
    claims = jwt.get_unverified_claims(ticket["token"])
    expired = jwt.encode(dict(claims, exp=1), settings.CHAT_SUBSCRIBE_KEY, algorithm="HS256")
    with pytest.raises(JWTError):
        chat_ticket.verify(expired, activity, ticket["room_id"])
    user = await db_session.get(User, student_profile.user_id)
    user.is_active = False
    await db_session.commit()
    assert (await client.post(issue, headers=actor)).status_code == 401
    check = await client.post(path + "/subscription-check",
                              json={"token": ticket["token"], "room": ticket["room_id"]})
    assert check.status_code == 403
