# """
# StampRule model - Defines how stamps are earned for an activity.
# Multiple rules per activity allow for flexible stamp systems.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING, Optional
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import StampRuleType

# if TYPE_CHECKING:
#     from app.models.activity import Activity
#     from app.models.stamp import Stamp


# class StampRule(SQLModel, table=True):
#     """
#     Defines rules for earning stamps in an activity.
#     An activity can have multiple stamp rules (e.g., 1 stamp for days 1-2, another for days 3-4).
    
#     Examples:
#     - SESSION_RANGE: Attend 2 out of sessions 1-3 → earn stamp
#     - ALL_SESSIONS: Attend all sessions → earn stamp
#     - PER_SESSION: 1 stamp per session attended
#     - MANUAL: President manually issues
#     """
#     __tablename__ = "stamp_rules" # type: ignore
#     __table_args__ = (
#         # Index for loading rules by activity
#         Index("idx_stamp_rules_activity_order", "activity_id", "display_order"),
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     activity_id: str = Field(
#         foreign_key="activities.id",
#         index=True,
#     )
    
#     # Rule Configuration
#     rule_type: StampRuleType = Field(sa_column_kwargs={"nullable": False})
#     name: str = Field(max_length=255)  # e.g., "Days 1-2 Attendance"
#     description: Optional[str] = Field(default=None)  # Explain rule to students
    
    # Rule Parameters (depend on rule_type)
    required_sessions: Optional[int] = Field(default=None)  # How many sessions to attend
    from_session_number: Optional[int] = Field(default=None)  # Start session (inclusive)
    to_session_number: Optional[int] = Field(default=None)  # End session (inclusive)
    
    # Dependencies
    dependent_on_rule_id: Optional[str] = Field(
        default=None,
        foreign_key="stamp_rules.id",
        description="If set, this rule can ONLY be earned if the parent rule is also earned."
    )
    
    # Display
    display_order: int = Field(default=1)  # Order to show rules to students
    
    # Timestamps
    created_at: datetime = Field(default_factory=datetime.utcnow)
    
    # Relationships (manually loaded for now)
    # activity: "Activity" = Relationship(back_populates="stamp_rules")
    stamps: list["Stamp"] = []
    
#     def __repr__(self) -> str:
#         return f"<StampRule(id={self.id}, activity_id={self.activity_id}, type={self.rule_type}, name={self.name})>"
