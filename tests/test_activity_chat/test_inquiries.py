from uuid import uuid4

import pytest

from app.services import activity_chat as chat
from tests.factories import assign_president, create_student, create_organization
from tests.test_activity_chat.test_http import auth, create


@pytest.fixture
async def discussion(client, db_session, student_profile, test_organization):
    actors = [student_profile] + [await create_student(db_session) for _ in range(3)]
    await assign_president(db_session, student=actors[0], organization=test_organization)
    await assign_president(db_session, student=actors[3], organization=await create_organization(db_session))
    activity = await create(client, test_organization, auth(actors[0]))
    path = f"/api/activities/{activity['id']}/discussion"
    link = (await client.get(path + "/announcement-link", headers=auth(actors[0]))).json()
    for actor in actors:
        res = await client.post("/api/discussions/join", headers=auth(actor),
                                json={"token": link["url"].split("token=")[1]})
        assert res.status_code == 200
    return path, actors


async def test_responder_scope(client, discussion, db_session):
    path, actors = discussion
    aid = int(path.split("/")[3])

    async def allowed(actor):
        room, member = await chat.member_room(db_session, aid, actor.id)
        return await chat.can_handle_activity_inquiries(db_session, room, member)

    assert [await allowed(a) for a in actors] == [True, False, False, False]
    url = path + f"/responders/{actors[2].id}"
    for actor in actors[1:]:
        assert (await client.put(url, headers=auth(actor), json={"enabled": True})).status_code == 403
    for enabled in (True, False):
        assert (await client.put(url, headers=auth(actors[0]), json={"enabled": enabled})).status_code == 204
        assert await allowed(actors[2]) == enabled
        assert (await client.put(path + "/pin", headers=auth(actors[2]), json={"sequence": None})).status_code == 403
