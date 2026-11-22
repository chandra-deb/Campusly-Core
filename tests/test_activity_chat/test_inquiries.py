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


async def test_private_send_and_reply(client, discussion):
    path, (manager, student, responder, outsider) = discussion

    async def post(actor, **fields):
        payload = dict(body="synthetic", client_message_id=str(uuid4()))
        return await client.post(path + "/messages", headers=auth(actor), json=payload | fields)

    key = str(uuid4())
    root = (await post(student, body="/private help", client_message_id=key)).json()
    assert root["private_owner_id"] == student.id and root["body"] == "help"
    assert (await post(student, body="help", visibility="private", client_message_id=key)).json() == root
    assert (await post(student, body="help", client_message_id=key)).status_code == 409
    parent = {"reply_to_message_id": root["id"]}
    assert (await post(outsider, **parent)).status_code == 404
    assert (await post(student, private_owner_id=outsider.id)).status_code == 422
    assert (await post(student, reply_to_message_id=str(uuid4()))).status_code == 404
    assert (await post(manager, visibility="public", **parent)).status_code == 422
    assert (await post(manager, kind="notice", **parent)).status_code == 422
    assert (await post(student, body="/private")).status_code == 422
    assert (await post(manager, **parent)).json()["private_owner_id"] == student.id
    assignment = path + f"/responders/{responder.id}"
    await client.put(assignment, headers=auth(manager), json={"enabled": True})
    reply = (await post(responder, **parent)).json()
    assert reply["private_owner_id"] == student.id
    await client.put(assignment, headers=auth(manager), json={"enabled": False})
    assert (await post(responder, client_message_id=reply["client_message_id"], **parent)).status_code == 404


async def test_scoped_history_and_cursor(client, discussion, test_organization):
    path, (manager, student, responder, outsider) = discussion

    async def send(actor, **fields):
        return (await client.post(path + "/messages", headers=auth(actor),
                                  json=dict(body="synthetic", client_message_id=str(uuid4())) | fields)).json()

    async def history(actor, **params):
        return (await client.get(path + "/messages", headers=auth(actor), params=params)).json()

    first = await send(student)
    hidden = await send(student, visibility="private")
    last = await send(outsider)
    for cursor in (0, first["sequence"], hidden["sequence"]):
        page = await history(outsider, after_sequence=cursor, limit=1)
        assert page["messages"] == ([first] if cursor == 0 else [last])
    assert (await history(student))["messages"] == [first, hidden, last]
    assign = path + f"/responders/{responder.id}"
    await client.put(assign, headers=auth(manager), json={"enabled": True})
    assert (await history(responder))["messages"] == [first, hidden, last]
    read = path + "/read-state"
    assert (await client.put(read, headers=auth(responder), json={"sequence": hidden["sequence"]})).status_code == 200
    await client.put(assign, headers=auth(manager), json={"enabled": False})
    assert (await history(responder))["last_seen_sequence"] == first["sequence"]
    for cursor in (hidden["sequence"], last["sequence"] + 1):
        assert (await client.put(read, headers=auth(outsider), json={"sequence": cursor})).status_code == 422
    second = await create(client, test_organization, auth(manager))
    other = f"/api/activities/{second['id']}/discussion"
    token = (await client.get(other + "/announcement-link", headers=auth(manager))).json()["url"].split("token=")[1]
    await client.post("/api/discussions/join", headers=auth(student), json={"token": token})
    assert (await client.post(other + "/messages", headers=auth(student), json=dict(
        body="reply", client_message_id=str(uuid4()), reply_to_message_id=hidden["id"]))).status_code == 404
