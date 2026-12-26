"""OrganizationPowerGrant model - Atomic delegated operational power grants for org members."""
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

import sqlalchemy as sa
from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, Relationship, SQLModel, func

if TYPE_CHECKING:
    from app.models.organization import Organization
    from app.models.student import Student
    from app.models.user import User


class OrganizationPowerGrant(SQLModel, table=True):
    """Per-organization, per-student atomic operational power grant with immutable audit trail."""

    __tablename__ = "organization_power_grants"  # type: ignore
    __table_args__ = (
        Index(
            "uq_org_power_grants_active",
            "org_id",
            "student_id",
            "power",
            unique=True,
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
        Index(
            "idx_org_power_grants_student_org_active",
            "student_id",
            "org_id",
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
        Index(
            "idx_org_power_grants_org_audit",
            "org_id",
            sa.text("granted_at DESC"),
            sa.text("id DESC"),
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    org_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        description="Organization where this power applies",
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            nullable=False,
        ),
        description="Student holding this power grant",
    )
    power: str = Field(
        sa_column=Column(String(64), nullable=False),
        description="Catalog operational power ID (never personal_assistant.use)",
    )
    granted_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        description="User who granted this power",
    )
    granted_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When this power was granted",
    )
    expires_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="Optional expiry timestamp (enforced immediately at query time)",
    )
    revoked_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        description="User who revoked this power (null for automatic expiry)",
    )
    revoked_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When this power was revoked",
    )
    revoke_reason: Optional[str] = Field(
        default=None,
        sa_column=Column(String(128), nullable=True),
        description="Reason for revocation (replaced, expiry_updated, member_removed, revoked, expired)",
    )

    # Relationships (explicit selectinload in queries; never eager-join by default)
    student: "Student" = Relationship()
    organization: "Organization" = Relationship()
    granted_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[OrganizationPowerGrant.granted_by]",
        }
    )
    revoked_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[OrganizationPowerGrant.revoked_by]",
        }
    )

    def __repr__(self) -> str:
        return (
            f"<OrganizationPowerGrant(id={self.id}, org_id={self.org_id}, "
            f"student_id={self.student_id}, power={self.power!r}, active={self.revoked_at is None})>"
        )
