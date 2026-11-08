"""Tests for PATCH /auth/me (display name and phone number).

Self-contained: builds its own SQLite engine with only the tables this endpoint
touches, because the shared conftest engine cannot create the full schema
(activities.questionnaire_schema is JSONB, which SQLite cannot render).
"""
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.asyncio.session import async_sessionmaker
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import create_access_token, hash_password
from app.models.enums import Department, UserType
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            SQLModel.metadata.create_all,
            tables=[
                User.__table__,
                Student.__table__,
                Organization.__table__,
                OrganizationRole.__table__,
            ],
        )

    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(session):
    from app.api.dependencies.core import get_redis, get_session
    from app.main import app

    async def override_get_session():
        yield session

    async def override_get_redis():
        return None

    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_redis] = override_get_redis

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac

    app.dependency_overrides.clear()


async def _make_student(session, *, email=None, phone=None):
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=email or f"{uuid.uuid4().hex[:8]}@university.edu",
        password_hash=hash_password("password123"),
        name="Test Student",
        user_type=UserType.STUDENT,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    student = Student(
        user_id=user_id,
        student_id=f"STU-{uuid.uuid4().hex[:8]}",
        department=Department.CST,
        year=2,
        phone=phone,
    )
    session.add(student)
    await session.flush()
    return student, user


def _headers(user) -> dict:
    token = create_access_token({"sub": user.id, "user_type": user.user_type.value})
    return {"Authorization": f"Bearer {token}"}


async def test_update_phone_only(client, session):
    student, user = await _make_student(session)

    response = await client.patch(
        "/api/auth/me", json={"phone": "+8615301593392"}, headers=_headers(user)
    )

    assert response.status_code == 200
    assert response.json()["student_profile"]["phone"] == "+8615301593392"
    await session.refresh(student)
    assert student.phone == "+8615301593392"


async def test_update_name_only_leaves_phone_untouched(client, session):
    student, user = await _make_student(session, phone="+8615301593392")

    response = await client.patch(
        "/api/auth/me", json={"name": "New Name"}, headers=_headers(user)
    )

    assert response.status_code == 200
    assert response.json()["name"] == "New Name"
    await session.refresh(student)
    assert student.phone == "+8615301593392"


async def test_update_both_fields(client, session):
    _, user = await _make_student(session)

    response = await client.patch(
        "/api/auth/me",
        json={"name": "Chandra Deb", "phone": "+8615301593392"},
        headers=_headers(user),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Chandra Deb"
    assert body["student_profile"]["phone"] == "+8615301593392"


async def test_local_number_gets_country_code(client, session):
    _, user = await _make_student(session)

    response = await client.patch(
        "/api/auth/me", json={"phone": "15301593392"}, headers=_headers(user)
    )

    assert response.status_code == 200
    assert response.json()["student_profile"]["phone"] == "+8615301593392"


async def test_wrong_length_is_rejected(client, session):
    _, user = await _make_student(session)

    for bad in ["+86153015933", "+86153015933924"]:
        response = await client.patch(
            "/api/auth/me", json={"phone": bad}, headers=_headers(user)
        )
        assert response.status_code == 422


async def test_explicit_null_clears_phone(client, session):
    student, user = await _make_student(session, phone="+8615301593392")

    response = await client.patch(
        "/api/auth/me", json={"phone": None}, headers=_headers(user)
    )

    assert response.status_code == 200
    assert response.json()["student_profile"]["phone"] is None
    await session.refresh(student)
    assert student.phone is None


async def test_empty_body_is_rejected(client, session):
    _, user = await _make_student(session)

    response = await client.patch("/api/auth/me", json={}, headers=_headers(user))

    assert response.status_code == 422


async def test_invalid_phone_is_rejected(client, session):
    _, user = await _make_student(session)

    response = await client.patch(
        "/api/auth/me", json={"phone": "123"}, headers=_headers(user)
    )

    assert response.status_code == 422


async def test_me_returns_phone(client, session):
    _, user = await _make_student(session, phone="+8615301593392")

    response = await client.get("/api/auth/me", headers=_headers(user))

    assert response.status_code == 200
    assert response.json()["student_profile"]["phone"] == "+8615301593392"


async def test_phone_update_does_not_touch_other_students(client, session):
    _, user = await _make_student(session)
    other, _ = await _make_student(session, phone="+8615301593393")

    await client.patch(
        "/api/auth/me", json={"phone": "+8615301593392"}, headers=_headers(user)
    )

    await session.refresh(other)
    assert other.phone == "+8615301593393"
