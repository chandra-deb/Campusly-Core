"""
StampRule model - Defines how stamps are earned for an activity.
Multiple rules per activity allow for flexible stamp systems.
"""

from datetime import datetime, timezone
import uuid
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime
from app.models.enums import StampRuleType

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.media_asset import MediaAsset
    from app.models.stamp import Stamp


class StampRule(SQLModel, table=True):
    """
    Defines rules for earning stamps in an activity.
    An activity can have multiple stamp rules (e.g., 1 stamp for days 1-2, another for days 3-4).
    
    Examples:
    - SESSION_RANGE: Attend 2 out of sessions 1-3 → earn stamp
    - ALL_SESSIONS: Attend all sessions → earn stamp
    - PER_SESSION: 1 stamp per session attended
    - MANUAL: President manually issues
    """
    __tablename__ = "stamp_rules"  # type: ignore
    __table_args__ = (
        # Index for loading rules by activity
        Index("idx_stamp_rules_activity_order", "activity_id", "display_order"),
        Index("idx_stamp_rules_image_asset", "stamp_image_asset_id"),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Activity this rule belongs to"
    )
    
    # Rule Configuration
    rule_type: StampRuleType = Field(
        description="Type of stamp rule (SESSION_RANGE, ALL_SESSIONS, PER_SESSION, MANUAL)"
    )
    name: str = Field(
        max_length=255,
        description="Rule name (e.g., 'Days 1-2 Attendance')"
    )
    description: Optional[str] = Field(
        default=None,
        description="Explain rule to students"
    )
    
    # Rule Parameters (depend on rule_type)
    required_sessions: Optional[int] = Field(
        default=None,
        description="How many sessions to attend"
    )
    from_session_number: Optional[int] = Field(
        default=None,
        description="Start session (inclusive)"
    )
    to_session_number: Optional[int] = Field(
        default=None,
        description="End session (inclusive)"
    )
    
    # Dependencies
    dependent_on_rule_id: Optional[int] = Field(
        default=None,
        foreign_key="stamp_rules.id",
        description="If set, this rule can ONLY be earned if the parent rule is also earned"
    )

    stamp_image_asset_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("media_assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        description="Optional custom image shown for this stamp rule"
    )
    
    # Display
    display_order: int = Field(
        default=1,
        description="Order to show rules to students"
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When rule was created"
    )
    
    # Relationships
    activity: "Activity" = Relationship(back_populates="stamp_rules")
    stamps: list["Stamp"] = Relationship(back_populates="stamp_rule")
    dependent_on_rule: Optional["StampRule"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[StampRule.dependent_on_rule_id]",
            "remote_side": "[StampRule.id]",
            "lazy": "joined"
        }
    )
    stamp_image_asset: Optional["MediaAsset"] = Relationship(
        back_populates="stamp_rules",
        sa_relationship_kwargs={
            "foreign_keys": "[StampRule.stamp_image_asset_id]",
            "lazy": "joined",
        }
    )

    @property
    def stamp_image_url(self) -> Optional[str]:
        """Derived public URL for API responses; never stored on the rule."""
        return self.stamp_image_asset.public_url if self.stamp_image_asset else None
    
    def __repr__(self) -> str:
        return f"<StampRule(id={self.id}, activity_id={self.activity_id}, type={self.rule_type.value}, name={self.name})>"
