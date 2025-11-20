"""
Authentication service - Business logic for user authentication.
Handles registration, login, token creation, and validation.
"""
from datetime import datetime
import uuid
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from fastapi import HTTPException, status
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType
from app.core.security import hash_password, verify_password
from app.schemas.auth import LoginRequest, RegisterRequest, RegisterAdminRequest

async def register_admin(
    registration_data: RegisterAdminRequest,
    session: AsyncSession
) -> User:
    """
    Register a new admin user.
    
    Args:
        registration_data: Registration form data
        session: Database session
    
    Returns:
        Created User object
    
    Raises:
        HTTPException: If email already exists
    """
    # Check if email already exists
    result = await session.exec(
        # TODO: change to email when email field is later auth oauth2 setup
        select(User).where(User.name == registration_data.name)
    )
    existing_user = result.first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Name already registered"
        )
    
    # Create User record
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=registration_data.email,
        password_hash=hash_password(registration_data.password),
        name=registration_data.name,
        user_type=UserType.ADMIN,
    )
    session.add(user)
    
    # Commit transaction
    await session.commit()
    await session.refresh(user)
    
    return user


async def register_student(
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


async def authenticate_user(
    login_data: LoginRequest,
    session: AsyncSession
) -> User:
    """
    Authenticate a user with email and password.
    
    Args:
        login_data: Login credentials
        session: Database session
    
    Returns:
        Authenticated User object
    
    Raises:
        HTTPException: If credentials are invalid or account is inactive
    """
    # Find user by email
    result = await session.exec(
        select(User).where(User.name == login_data.name)
    )
    user: User|None = result.first()
    
    # Verify user exists and password is correct
    if not user or not verify_password(login_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    return user






