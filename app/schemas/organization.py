from typing import Optional
from pydantic import BaseModel, Field

class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=64, description="Name of the organization")
    description: Optional[str] = Field(None, description="Description of the organization")

class OrganizationResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    is_active: bool
    created_by: str
    
    class Config:
        from_attributes = True
