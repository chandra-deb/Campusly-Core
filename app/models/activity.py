# """
# Activity model - Main entity for events/activities organized by student organizations.
# """

# from datetime import datetime, date
# from typing import  Optional
# from sqlmodel import SQLModel, Field,  Index
# from app.models.enums import ActivityStatus, ActivityType




# class Activity(SQLModel, table=True):
#     """
#     Activity/Event organized by a student organization.
#     Can be multi-day with sessions, attendance tracking, and stamps.
#     """
    
#     # Primary Key
#     id: int | None = Field(default=None, primary_key=True)

    
#     # Foreign Keys
#     org_id: str = Field(
#         foreign_key="organizations.id",
#         index=True,
#     )
#     created_by: str = Field(
#         foreign_key="users.id",
#         index=True,
#     )
    
#     # Activity Info
#     title: str = Field(max_length=255)
#     description: Optional[str] = Field(default=None)
#     location: Optional[str] = Field(default=None, max_length=500)
#     category: Optional[str] = Field(default=None, max_length=100)  # e.g., "Technology", "Business"
#     type: ActivityType = Field(sa_column_kwargs={"nullable": False})
    
#     # Capacity & Waitlist
#     max_participants: Optional[int] = Field(default=None)  # NULL = unlimited
#     has_waitlist: bool = Field(default=False)
#     waitlist_max: Optional[int] = Field(default=None)  # NULL = unlimited waitlist
    
#     # Registration Period
#     registration_open: Optional[datetime] = Field(default=None)
#     registration_close: Optional[datetime] = Field(default=None)
    
#     # Activity Period
#     start_date: date = Field(index=True)
#     end_date: date
    
#     # Status
#     status: ActivityStatus = Field(
#         default=ActivityStatus.DRAFT,
#         index=True,
#         sa_column_kwargs={"nullable": False}
#     )
    
#     # Timestamps
#     created_at: datetime = Field(default_factory=datetime.utcnow)
#     updated_at: datetime = Field(default_factory=datetime.utcnow)
#     published_at: Optional[datetime] = Field(default=None)
    
    # Relationships
    # organization: "Organization" = Relationship(back_populates="activities")
    # creator: "User" = Relationship(back_populates="created_activities")
    sessions: list["ActivitySession"] = []
    stamp_rules: list["StampRule"] = []
    # registrations: list["ActivityRegistration"] = Relationship(back_populates="activity")
    # waitlist_entries: list["RegistrationWaitlist"] = Relationship(back_populates="activity")
    # certificates: list["Certificate"] = Relationship(back_populates="activity")
    
#     def __repr__(self) -> str:
#         return f"<Activity(id={self.id}, title={self.title}, status={self.status})>"
