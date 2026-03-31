from typing import Optional
from pydantic import BaseModel, Field
from app.models.enums import OrgRole

class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=64, description="Name of the organization")
    description: Optional[str] = Field(None, description="Description of the organization")

class AssignPresidentRequest(BaseModel):
    student_user_id: str = Field(..., description="UUID of the student user to assign as president")

class OrganizationResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    is_active: bool
    created_by: str
    
    model_config = {"from_attributes": True}


class OrganizationInfoResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    is_active: bool

    model_config = {"from_attributes": True}
        

class OrganizationRoleResponse(BaseModel):
    id: int
    student_id: int
    org_id: int
    role: OrgRole
    is_active: bool
    
    model_config = {"from_attributes": True}
        


class PresidentInfoResponse(BaseModel):
    """Response schema for organization president information."""
    # From OrganizationRole
    role_id: int
    assigned_at: str  # datetime as ISO string
    is_active: bool
    
    # From Student
    student_id: str  # University student ID
    department: str
    year: int
    phone: Optional[str] = None
    
    # From User
    user_id: str
    name: str
    email: str
    
    model_config = {"from_attributes": True}
        
