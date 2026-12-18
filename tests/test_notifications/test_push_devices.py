"""Authenticated FCM device-token registration and unregistration tests."""

from sqlmodel import select

from app.core.security import create_access_token
from app.models.push_device import PushDevice
from app.models.user import User
from app.services.push_device_service import list_tokens_for_active_users
from tests.factories import create_student, create_user


def _auth(user) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': user.id})}"}


TOKEN_A = "fcm-token-A-1234567890:APA91bA"
TOKEN_B = "fcm-token-B-1234567890:APA91bB"
TOKEN_C = "fcm-token-C-1234567890:APA91bC"


async def test_register_requires_authentication(client):
    response = await client.post(
        "/api/notifications/devices",
        json={"token": TOKEN_A, "platform": "android"},
    )
    assert response.status_code in (401, 403)


async def test_register_and_refresh_device_token(client, db_session):
    student = await create_student(db_session)

    response = await client.post(
        "/api/notifications/devices",
        headers=_auth(student.user),
        json={"token": TOKEN_A, "platform": "android"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Device registered"

    row = (await db_session.exec(select(PushDevice).where(PushDevice.token == TOKEN_A))).one()
    assert row.user_id == student.user_id
    assert row.platform == "android"

    # Token refresh atomically replaces the old device token for this user.
    refreshed = await client.post(
        "/api/notifications/devices",
        headers=_auth(student.user),
        json={
            "token": TOKEN_B,
            "platform": "android",
            "previous_token": TOKEN_A,
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    rows = (await db_session.exec(select(PushDevice).where(PushDevice.user_id == student.user_id))).all()
    assert [row.token for row in rows] == [TOKEN_B]


async def test_register_stale_token_reassigns_to_new_authenticated_owner(client, db_session):
    first = await create_student(db_session)
    second = await create_student(db_session)

    assert (
        await client.post(
            "/api/notifications/devices",
            headers=_auth(first.user),
            json={"token": TOKEN_A},
        )
    ).status_code == 200
    assert (
        await client.post(
            "/api/notifications/devices",
            headers=_auth(second.user),
            json={"token": TOKEN_A},
        )
    ).status_code == 200

    row = (await db_session.exec(select(PushDevice).where(PushDevice.token == TOKEN_A))).one()
    assert row.user_id == second.user_id


async def test_previous_token_cannot_delete_another_users_token(client, db_session):
    first = await create_student(db_session)
    second = await create_student(db_session)

    await client.post(
        "/api/notifications/devices",
        headers=_auth(first.user),
        json={"token": TOKEN_A},
    )
    response = await client.post(
        "/api/notifications/devices",
        headers=_auth(second.user),
        json={"token": TOKEN_B, "previous_token": TOKEN_A},
    )
    assert response.status_code == 200, response.text

    rows = (await db_session.exec(select(PushDevice))).all()
    tokens_by_owner = {row.token: row.user_id for row in rows}
    assert tokens_by_owner[TOKEN_A] == first.user_id
    assert tokens_by_owner[TOKEN_B] == second.user_id


async def test_unregister_is_scoped_to_current_user_and_idempotent(client, db_session):
    first = await create_student(db_session)
    second = await create_student(db_session)

    await client.post(
        "/api/notifications/devices",
        headers=_auth(first.user),
        json={"token": TOKEN_A},
    )
    await client.post(
        "/api/notifications/devices",
        headers=_auth(second.user),
        json={"token": TOKEN_B},
    )

    # Another user's unregister attempt cannot remove first's token.
    wrong_owner = await client.post(
        "/api/notifications/devices/unregister",
        headers=_auth(second.user),
        json={"token": TOKEN_A},
    )
    assert wrong_owner.status_code == 200
    assert (
        await db_session.exec(select(PushDevice).where(PushDevice.token == TOKEN_A))
    ).first() is not None

    removed = await client.post(
        "/api/notifications/devices/unregister",
        headers=_auth(first.user),
        json={"token": TOKEN_A},
    )
    assert removed.status_code == 200
    assert (
        await db_session.exec(select(PushDevice).where(PushDevice.token == TOKEN_A))
    ).first() is None

    # Repeating logout cleanup is harmless.
    again = await client.post(
        "/api/notifications/devices/unregister",
        headers=_auth(first.user),
        json={"token": TOKEN_A},
    )
    assert again.status_code == 200


async def test_register_validates_token_and_platform(client, db_session):
    student = await create_student(db_session)
    headers = _auth(student.user)

    for payload in (
        {"token": "short", "platform": "android"},
        {"token": "has spaces in token", "platform": "android"},
        {"token": TOKEN_A, "platform": "ios"},
    ):
        response = await client.post(
            "/api/notifications/devices", headers=headers, json=payload
        )
        assert response.status_code == 422, payload


async def test_inactive_user_cannot_register_token(client, db_session):
    user = await create_user(db_session, is_active=False)
    response = await client.post(
        "/api/notifications/devices",
        headers=_auth(user),
        json={"token": TOKEN_A},
    )
    assert response.status_code in (401, 403)


async def test_active_user_token_query_excludes_inactive_users(db_session):
    active = await create_student(db_session)
    inactive_user = await create_user(db_session, is_active=False)
    db_session.add(PushDevice(token=TOKEN_A, user_id=active.user_id))
    db_session.add(PushDevice(token=TOKEN_C, user_id=inactive_user.id))
    await db_session.flush()

    grouped = await list_tokens_for_active_users(db_session)
    assert grouped == {active.user_id: [TOKEN_A]}
