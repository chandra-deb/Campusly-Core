from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, update
from sqlmodel import select

from app.models import ActivityRegistration
from app.models.chat import ChatMessage
from app.services.activity_chat import CONFIRM_DELETE
from tests.factories import assign_president, create_student
from tests.test_activity_chat.test_http import auth, create


async def test_joined_discussions_only_include_memberships_and_public_activity(
    client, db_session, test_organization, student_profile, admin_token,
):
    manager = auth(student_profile)
    alice, bob = [auth(await create_student(db_session)) for _ in range(2)]
    await assign_president(db_session, student=student_profile, organization=test_organization)
    mine = "/api/me/discussions"
    assert (await client.get(mine)).status_code in (401, 403)
    assert (await client.get(mine, headers={"Authorization": f"Bearer {admin_token}"})).status_code == 403

    async def list_for(headers):
        response = await client.get(mine, headers=headers)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        return response.json()

    assert await list_for(alice) == []
    memberships = []
    for index, members in enumerate([(alice, bob, manager), (alice,), (alice,), (bob,), ()]):
        activity = await create(client, test_organization, manager)
        path = f"/api/activities/{activity['id']}/discussion"
        link = await client.get(path + "/announcement-link", headers=manager)
        token = link.json()["url"].split("token=")[1]
        for headers in members:
            joined = await client.post("/api/discussions/join", headers=headers, json={"token": token})
            assert joined.status_code == 200
        if members:
            memberships.append((path, joined.json()))
        if index == 0:
            repeated = await client.post("/api/discussions/join", headers=alice, json={"token": token})
            assert repeated.json() == memberships[0][1]

    shared, alice_only, empty, bob_only = memberships
    assert await db_session.scalar(select(func.count()).select_from(ActivityRegistration)) == 0
    assert (await client.get(alice_only[0] + "/messages", headers=bob)).status_code == 404
    assert (await client.get(bob_only[0] + "/messages", headers=alice)).status_code == 404

    messages = shared[0] + "/messages"

    async def send(path, headers, body, **fields):
        response = await client.post(path + "/messages", headers=headers, json={
            "body": body, "client_message_id": str(uuid4()), **fields,
        })
        assert response.status_code == 201
        return response.json()

    public = await send(shared[0], alice, "x" * 200)
    newer = await send(alice_only[0], alice, "Newer public post")
    public_time = datetime.fromisoformat(public["created_at"])
    # Savepoints share a transaction timestamp. Give each activity a distinct time.
    await db_session.exec(update(ChatMessage).where(ChatMessage.id == UUID(newer["id"])).values(
        created_at=public_time + timedelta(minutes=1),
    ))
    await db_session.commit()
    alice_before, bob_before, manager_before = [
        await list_for(headers) for headers in (alice, bob, manager)
    ]
    assert {row["activity_id"] for row in alice_before} == {
        membership["activity_id"] for _, membership in memberships[:3]
    }
    assert {row["activity_id"] for row in bob_before} == {
        shared[1]["activity_id"], bob_only[1]["activity_id"],
    }
    assert len(alice_before) == 3 and len(bob_before) == 2
    assert alice_before[0]["room_id"] == alice_only[1]["room_id"]
    assert manager_before == [{
        **shared[1],
        "activity_title": "Synthetic activity",
        "organization_name": test_organization.name,
        "latest_public_preview": "x" * 160,
        "latest_public_at": public["created_at"],
    }]
    assert next(row for row in alice_before if row["room_id"] == empty[1]["room_id"])[
        "latest_public_at"
    ] is None

    inquiry = await send(shared[0], alice, "Private question", visibility="private")
    await send(shared[0], manager, "Private answer", reply_to_message_id=inquiry["id"])
    await send(empty[0], alice, "Private-only room activity", visibility="private")
    await db_session.exec(update(ChatMessage).where(ChatMessage.private_owner_id.is_not(None)).values(
        created_at=public_time + timedelta(minutes=2),
    ))
    await db_session.commit()
    assert await list_for(alice) == alice_before
    assert await list_for(bob) == bob_before
    assert await list_for(manager) == manager_before
    assert (await client.get(messages, headers=bob)).json()["messages"] == [public]

    deleted = await client.request(
        "DELETE", shared[0], headers=manager, json={"confirmation": CONFIRM_DELETE},
    )
    assert deleted.status_code == 204
    assert (await client.get(messages, headers=alice)).status_code == 404
    assert await list_for(alice) == [row for row in alice_before if row["room_id"] != shared[1]["room_id"]]
    assert await list_for(bob) == [row for row in bob_before if row["room_id"] != shared[1]["room_id"]]
