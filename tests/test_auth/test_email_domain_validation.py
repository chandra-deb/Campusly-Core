import pytest
from pydantic import ValidationError

from app.models.enums import Department
from app.schemas.auth import (
    RegisterRequest,
    LoginRequest,
    ForgotPasswordRequest,
)


def test_register_rejects_non_university_email() -> None:
    with pytest.raises(ValidationError) as exc_info:
        RegisterRequest(
            email="student@gmail.com",
            password="Password123",
            name="Test Student",
            student_id="STU2026001",
            department=Department.CST,
            year=2,
            phone="13800138000",
        )

    assert "Only @nuist.edu.cn email addresses are allowed" in str(exc_info.value)


def test_login_normalizes_uppercase_university_email() -> None:
    payload = LoginRequest(
        email="Student@NUIST.EDU.CN",
        password="Password123",
    )

    assert payload.email == "student@nuist.edu.cn"


def test_forgot_password_rejects_non_university_email() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ForgotPasswordRequest(email="user@example.com")

    assert "Only @nuist.edu.cn email addresses are allowed" in str(exc_info.value)
