"""Admin provisioning must not be a public privilege-escalation path."""
import pytest
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.enums import UserType
from app.models.user import User


def registration_payload():
    return {
        "email": f"provisioned-admin@{settings.UNIVERSITY_EMAIL_DOMAIN}",
        "password": "Provisioned123!",
        "name": "Provisioned Admin",
    }


@pytest.mark.parametrize("actor,expected_status", [
    ("anonymous", 403),
    ("student", 403),
    ("forged_admin_claim", 403),
    ("inactive_admin", 401),
    ("demoted_admin", 403),
    ("invalid_token", 401),
])
async def test_admin_registration_rejects_untrusted_callers(
    client, db_session, student_user, admin_user, monkeypatch, actor, expected_status,
):
    from unittest.mock import AsyncMock
    from app.api.endpoints import auth

    provision = AsyncMock()
    monkeypatch.setattr(auth, "register_admin", provision)
    headers = {}
    if actor != "anonymous":
        user = student_user if actor in {"student", "forged_admin_claim"} else admin_user
        if actor == "inactive_admin":
            user.is_active = False
        elif actor == "demoted_admin":
            user.user_type = UserType.STUDENT
        await db_session.flush()
        # A claimed admin role must not override the current database role.
        token = create_access_token({"sub": user.id, "user_type": "ADMIN"})
        headers["Authorization"] = "Bearer " + ("invalid-token" if actor == "invalid_token" else token)

    payload = registration_payload()
    response = await client.post("/api/auth/register/admin", headers=headers, json=payload)

    assert response.status_code == expected_status, response.text
    provision.assert_not_awaited()
    assert (await db_session.exec(select(User).where(User.email == payload["email"]))).one_or_none() is None


async def test_admin_registration_has_no_public_first_admin_exception(client, db_session):
    assert (await db_session.exec(select(User).where(User.user_type == UserType.ADMIN))).first() is None

    response = await client.post("/api/auth/register/admin", json=registration_payload())

    assert response.status_code == 403
    assert (await db_session.exec(select(User).where(User.user_type == UserType.ADMIN))).first() is None


async def test_active_admin_can_provision_another_admin(client, db_session, admin_token):
    payload = registration_payload()
    response = await client.post("/api/auth/register/admin",
        headers={"Authorization": f"Bearer {admin_token}"}, json=payload)

    assert response.status_code == 201, response.text
    user = (await db_session.exec(select(User).where(User.email == payload["email"]))).one()
    assert user.user_type == UserType.ADMIN and user.is_active and user.email_verified
    assert user.password_hash != payload["password"]
    login = await client.post("/api/auth/login", json={
        "email": payload["email"], "password": payload["password"],
    })
    assert login.status_code == 200, login.text
    assert login.json()["access_token"]


async def test_public_student_registration_cannot_assign_admin_role(client, db_session):
    payload = {
        **registration_payload(), "student_id": "PUBLIC-STUDENT-001",
        "department": "CST", "year": 1,
        "user_type": "ADMIN", "email_verified": True,
    }
    response = await client.post("/api/auth/register", json=payload)

    assert response.status_code == 201, response.text
    user = (await db_session.exec(select(User).where(User.email == payload["email"]))).one()
    assert user.user_type == UserType.STUDENT and not user.email_verified


def test_admin_registration_openapi_requires_bearer_authentication():
    from app.main import app

    operation = app.openapi()["paths"]["/api/auth/register/admin"]["post"]
    assert {"HTTPBearer": []} in operation["security"]
