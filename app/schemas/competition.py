from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
from app.models.enums import PlatformType

class HackerRankResultItem(BaseModel):
    rank: int = Field(..., ge=1, description="Participant's rank in the competition")
    score: float = Field(..., ge=0, description="Total score achieved")
    time_taken: float = Field(..., ge=0, description="Total time taken in seconds/minutes")
    index: int = Field(..., ge=0, description="Original index in the platform's leaderboard")
    hacker: str = Field(..., min_length=1, max_length=255, description="Platform handle (e.g. username)")
    avatar: Optional[str] = Field(None, max_length=1000, description="URL of the user's avatar")
    timestamp: int = Field(..., gt=0, description="Epoch timestamp of the result generation")

class CompetitionResultImportRequest(BaseModel):
    activity_id: int = Field(..., gt=0, description="ID of the associated activity")
    platform: PlatformType = Field(..., description="Competition platform these results came from")
    results: List[HackerRankResultItem] = Field(..., min_length=1, max_length=5000, description="List of competition results to import")

class ImportResponse(BaseModel):
    total_imported: int
    unmatched_handles: List[str]

class CompetitionParticipantItem(BaseModel):
    student_id: int
    student_name: str
    student_department: str
    handle: Optional[str] = None
    registered_at: datetime

class CompetitionParticipantResponse(BaseModel):
    activity_id: int
    activity_title: str
    required_platform: Optional[PlatformType] = None
    participants: List[CompetitionParticipantItem]
    participant_count: int
    missing_handle_count: int

class CompetitionResultItemResponse(BaseModel):
    rank: int = Field(..., description="Participant's rank in the competition")
    score: float = Field(..., description="Total score achieved")
    time_taken: float = Field(..., description="Total time taken")
    handle: str = Field(..., description="Platform handle")
    avatar_url: Optional[str] = Field(None, description="URL of the user's avatar")
    student_id: int = Field(..., description="Student ID")
    student_name: str = Field(..., description="Student Name")
    student_department: str = Field(..., description="Student Department")

class CompetitionResultsListResponse(BaseModel):
    activity_id: int
    activity_title: str
    platform: PlatformType
    total_participants: int
    results: List[CompetitionResultItemResponse]
