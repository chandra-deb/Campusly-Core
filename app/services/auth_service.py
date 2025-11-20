"""
Authentication service - Business logic for user authentication.
Handles registration, login, token creation, and validation.
"""
import uuid
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from fastapi import HTTPException, status
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType
from app.core.security import hash_password
from app.schemas.auth import RegisterRequest

async def register_user(
    # TODO: make RegisterRequest align with User and Student models
    registration_data: RegisterRequest,
    session: AsyncSession
) -> User:
    """
    Register a new student user.
    
    Creates both User and Student records in a transaction.
    
    Args:
        registration_data: Registration form data
        session: Database session
    
    Returns:
        Created User object
    
    Raises:
        HTTPException: If email or student_id already exists
    """
    # Check if email already exists
    result = await session.exec(
        select(User).where(User.email == registration_data.email)
    )
    existing_user = result.first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )
    
    # Check if student_id already exists
    result = await session.exec(
        select(Student).where(Student.student_id == registration_data.student_id)
    )
    existing_student = result.first()
    if existing_student:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Student ID already registered"
        )
    
    # Create User record
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=registration_data.email,
        password_hash=hash_password(registration_data.password),
        name=registration_data.name,
        user_type=UserType.STUDENT,
    )
    session.add(user)
    
    # Create Student profile
    student = Student(
        user_id=user_id,
        student_id=registration_data.student_id,
        department=registration_data.department,
        year=registration_data.year,
        phone=registration_data.phone
    )
    session.add(student)
    
    # Commit transaction
    await session.commit()
    await session.refresh(user)
    
    return user


