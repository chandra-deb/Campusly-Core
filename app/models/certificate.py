"""
Certificate model - Official participation/achievement certificates.
Issued to students after activity completion.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime
from app.models.enums import CertificateType

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.activity import Activity
    from app.models.user import User


class Certificate(SQLModel, table=True):
    """
    Official certificate for activity participation or achievement.
    
    Types:
    1. PARTICIPATION: Basic certificate for attending
    2. COMPLETION: Certificate for completing all requirements
    3. ACHIEVEMENT: Special recognition (competition winner, excellence)
    4. CUSTOM: President-defined certificate
    
    Features:
    - Unique certificate number (for verification)
    - Verification URL: https://yourapp.com/verify/ABC123XYZ
    - PDF file path for download
    - Digital signature (hash) for authenticity
    
    Example:
    Student 123 completes "4-Day Leadership Camp":
    - Type: COMPLETION
    - Certificate Number: CERT-2025-00123
    - Verification Code: ABC123XYZ
    - PDF: /certificates/2025/cert_00123.pdf
    - Issued by: President (user_id = 456)
    """
    __tablename__ = "certificates"  # type: ignore
    __table_args__ = (
        # Indexes for queries
        Index("idx_certificates_student_activity", "student_id", "activity_id"),
        Index("idx_certificates_verification_code", "verification_code", unique=True),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    activity_id: int = Field(
        foreign_key="activities.id",
        index=True,
        description="Activity this certificate is for"
    )
    
    student_id: int = Field(
        foreign_key="students.id",
        index=True,
        description="Student receiving the certificate"
    )
    
    issued_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User who issued the certificate (president or admin)"
    )
    
    # Certificate Info
    type: CertificateType = Field(
        sa_column_kwargs={"name": "type"},
        description="Type of certificate (PARTICIPATION, COMPLETION, WINNER, SPECIAL)"
    )
    
    verification_code: str = Field(
        unique=True,
        max_length=50,
        index=True,
        description="Unique code for certificate verification"
    )
    
    # File Storage
    pdf_url: Optional[str] = Field(
        default=None,
        max_length=500,
        description="URL to the certificate PDF file"
    )
    
    # Timestamps
    issued_on: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When certificate was issued"
    )
    
    # Revocation (if issued by mistake)
    is_revoked: bool = Field(
        default=False,
        description="Whether certificate has been revoked"
    )
    revoked_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When certificate was revoked"
    )
    revoked_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User who revoked the certificate"
    )
    
    # Relationships
    activity: "Activity" = Relationship(back_populates="certificates")
    student: "Student" = Relationship(back_populates="certificates")
    issued_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Certificate.issued_by]",
            "lazy": "joined"
        }
    )
    revoked_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Certificate.revoked_by]",
            "lazy": "joined"
        }
    )
    
    def __repr__(self) -> str:
        return f"<Certificate(id={self.id}, student_id={self.student_id}, type={self.type.value}, revoked={self.is_revoked})>"
