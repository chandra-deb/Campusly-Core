# """
# Certificate model - Official participation/achievement certificates.
# Issued to students after activity completion.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING, Optional
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import CertificateType

# if TYPE_CHECKING:
#     from app.models.student import Student
#     from app.models.activity import Activity
#     from app.models.user import User


# class Certificate(SQLModel, table=True):
#     """
#     Official certificate for activity participation or achievement.
    
#     Types:
#     1. PARTICIPATION: Basic certificate for attending
#     2. COMPLETION: Certificate for completing all requirements
#     3. ACHIEVEMENT: Special recognition (competition winner, excellence)
#     4. CUSTOM: President-defined certificate
    
#     Features:
#     - Unique certificate number (for verification)
#     - Verification URL: https://yourapp.com/verify/ABC123XYZ
#     - PDF file path for download
#     - Digital signature (hash) for authenticity
    
#     Example:
#     Student 123 completes "4-Day Leadership Camp":
#     - Type: COMPLETION
#     - Certificate Number: CERT-2025-00123
#     - Verification Code: ABC123XYZ
#     - PDF: /certificates/2025/cert_00123.pdf
#     - Issued by: President (user_id = 456)
#     """
#     __tablename__ = "certificates" # type: ignore
#     __table_args__ = (
#         # Indexes for queries
#         Index("idx_certificates_student", "student_id"),
#         Index("idx_certificates_activity", "activity_id"),
#         Index("idx_certificates_number", "certificate_number", unique=True),
#         Index("idx_certificates_verification_code", "verification_code", unique=True),
#         Index("idx_certificates_issued_date", "issued_at"),
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     student_id: str = Field(
#         foreign_key="students.id",
#         index=True,
#     )
    
#     activity_id: str = Field(
#         foreign_key="activities.id",
#         index=True,
#     )
    
#     issued_by: str = Field(
#         foreign_key="users.id",
#         index=True,
#     )
    
#     # Certificate Info
#     certificate_type: CertificateType = Field(index=True)
#     certificate_number: str = Field(unique=True, max_length=50)  # e.g., "CERT-2025-00123"
#     title: str = Field(max_length=255)  # e.g., "Certificate of Achievement"
#     description: str | None = Field(default=None, max_length=1000)
    
#     # Verification
#     verification_code: str = Field(unique=True, max_length=50)  # Short code for public verification
    
#     # File Storage
#     file_path: str | None = Field(default=None, max_length=500)  # Path to PDF file
#     file_url: str | None = Field(default=None, max_length=500)  # Public URL for download
    
#     # Digital Signature (for authenticity)
#     signature_hash: str | None = Field(default=None, max_length=128)  # SHA256 hash
    
#     # Timestamps
#     issued_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    
#     # Optional: Revocation (if issued by mistake)
#     is_revoked: bool = Field(default=False)
#     revoked_at: datetime | None = Field(default=None)
#     revoked_by: str | None = Field(
#         default=None,
#         foreign_key="users.id",
#     )
#     revocation_reason: str | None = Field(default=None, max_length=500)
    
#     # Relationships
#     # student: "Student" = Relationship(back_populates="certificates")
#     # activity: "Activity" = Relationship(back_populates="certificates")
#     # issued_by_user: "User" = Relationship(sa_relationship_kwargs={"foreign_keys": "[Certificate.issued_by]"})
#     # revoked_by_user: Optional["User"] = Relationship(sa_relationship_kwargs={"foreign_keys": "[Certificate.revoked_by]"})
    
#     def __repr__(self) -> str:
#         return f"<Certificate(id={self.id}, number={self.certificate_number}, student_id={self.student_id}, type={self.certificate_type.value}, revoked={self.is_revoked})>"
