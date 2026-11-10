from uuid import uuid4
from unittest.mock import AsyncMock

import pytest

from app.core.security import hash_password
from app.models.enums import Department, UserType
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.services import auth_service


@pytest.mark.asyncio
async def test_register_student_sets_verification_ttl_to_10_minutes(db_session, monkeypatch) -> None:
    monkeypatch.setattr(auth_service.settings, "SEND_VERIFICATION_EMAIL_ON_REGISTER", True)
    monkeypatch.setattr(auth_service, "generate_verification_code", lambda: "123456")

    async def fake_send_verification_email(to: str, code: str) -> bool:
        return True

    def fake_send_email_background(coro) -> None:
        coro.close()

    monkeypatch.setattr(auth_service, "send_verification_email", fake_send_verification_email)
    monkeypatch.setattr(auth_service, "send_email_background", fake_send_email_background)

    redis_client = AsyncMock()
    request = RegisterRequest(
        email="student1@nuist.edu.cn",
        password="Password123",
        name="Student One",
        student_id="STU2026001",
        department=Department.CST,
        year=2,
        phone="13800138000",
    )

    created_user = await auth_service.register_student(request, db_session, redis_client)

    redis_client.setex.assert_awaited_once_with(
        f"{auth_service.VERIFY_EMAIL_PREFIX}{created_user.id}",
        600,
        "123456",
    )


@pytest.mark.asyncio
async def test_resend_verification_sets_ttl_to_10_minutes(db_session, monkeypatch) -> None:
    monkeypatch.setattr(auth_service, "generate_verification_code", lambda: "654321")

    async def fake_send_verification_email(to: str, code: str) -> bool:
        return True

    def fake_send_email_background(coro) -> None:
        coro.close()

    monkeypatch.setattr(auth_service, "send_verification_email", fake_send_verification_email)
    monkeypatch.setattr(auth_service, "send_email_background", fake_send_email_background)

    user = User(
        id=str(uuid4()),
        email="student2@nuist.edu.cn",
        password_hash=hash_password("Password123"),
        name="Student Two",
        user_type=UserType.STUDENT,
        email_verified=False,
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()

    redis_client = AsyncMock()

    await auth_service.resend_verification_email(user.email, db_session, redis_client)

    redis_client.setex.assert_awaited_once_with(
        f"{auth_service.VERIFY_EMAIL_PREFIX}{user.id}",
        600,
        "654321",
    )
