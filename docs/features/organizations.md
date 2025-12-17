# Organizations

## Summary

Organizations are student groups (clubs, societies) managed by university admins. Each organization can have a president who manages activities for that organization.

---

## Problem

- University needs to manage multiple student organizations
- Each organization needs a leader (president) to manage activities
- Presidents change over time and need to be reassigned
- Activities must belong to specific organizations

---

## Solution

- Admins create organizations
- Admins assign students as presidents
- Presidents can only manage their organization's activities
- Organization-activity relationship enforces ownership

---

## User Flows

### Admin: Create Organization

```
1. Admin logs into system
2. Admin navigates to "Organizations"
3. Admin clicks "Create Organization"
4. Admin enters:
   - Name (unique)
   - Description (optional)
5. System creates organization
6. Organization is now ready for president assignment
```

### Admin: Assign President

```
1. Admin selects organization
2. Admin clicks "Assign President"
3. Admin searches for student by:
   - Email, OR
   - Student ID, OR
   - Name
4. Admin selects student
5. System creates OrganizationRole record
6. Student now has president permissions for this org
```

### President Perspective

```
1. Student logs in normally
2. System checks organization_roles
3. If student has PRESIDENT role:
   - Show "President Dashboard" for that org
   - Allow activity creation
   - Allow attendance management
4. Student retains normal student features too
```

---

## Data Model

### Organization

```python
class Organization:
    id: int              # Auto-increment primary key
    name: str            # Unique organization name
    description: str     # Optional description
    created_by: str      # FK → User (admin who created)
    is_active: bool      # Active status
    created_at: datetime # Creation timestamp
```

### OrganizationRole

```python
class OrganizationRole:
    id: int              # Auto-increment primary key
    student_id: int      # FK → Student
    org_id: int          # FK → Organization
    role: str            # "PRESIDENT" or "MEMBER"
    assigned_at: datetime
    assigned_by: str     # FK → User (admin)
```

**Constraint**: Only one PRESIDENT per organization.

### Relationships

```
Organization 1:N OrganizationRole (one org, many roles)
Student 1:N OrganizationRole (one student, multiple org roles)
Organization 1:N Activity (one org owns many activities)
```

---

## API Endpoints

### Create Organization

```http
POST /api/admin/organizations
Authorization: Basic <admin-credentials>
Content-Type: application/json

{
  "name": "Tech Innovation Club",
  "description": "A club for technology enthusiasts"
}
```

**Response**: `201 Created`
```json
{
  "id": 1,
  "name": "Tech Innovation Club",
  "description": "A club for technology enthusiasts",
  "is_active": true,
  "created_at": "2024-01-15T10:00:00Z"
}
```

### List Organizations

```http
GET /api/admin/organizations
Authorization: Basic <admin-credentials>
```

**Response**: `200 OK`
```json
[
  {
    "id": 1,
    "name": "Tech Innovation Club",
    "description": "A club for technology enthusiasts",
    "is_active": true,
    "created_at": "2024-01-15T10:00:00Z"
  },
  {
    "id": 2,
    "name": "Business Society",
    "description": "Future business leaders",
    "is_active": true,
    "created_at": "2024-01-16T09:00:00Z"
  }
]
```

### Assign President

```http
POST /api/admin/organizations/{org_id}/president
Authorization: Basic <admin-credentials>
Content-Type: application/json

{
  "student_user_id": "uuid-of-student-user"
}
```

**Response**: `200 OK`
```json
{
  "id": 1,
  "student_id": 5,
  "org_id": 1,
  "role": "PRESIDENT",
  "assigned_at": "2024-01-20T14:00:00Z"
}
```

### Get President Info

```http
GET /api/admin/organizations/{org_id}/president
Authorization: Basic <admin-credentials>
```

**Response**: `200 OK`
```json
{
  "role_id": 1,
  "name": "Jane Smith",
  "email": "jane.smith@university.edu",
  "student_id": "2023123456",
  "department": "Computer Science",
  "assigned_at": "2024-01-20T14:00:00Z"
}
```

---

## Business Rules

### Organization Creation

| Rule | Description |
|------|-------------|
| Unique name | No two organizations can have the same name |
| Admin only | Only ADMIN users can create organizations |
| Active by default | New organizations are active |

### President Assignment

| Rule | Description |
|------|-------------|
| One president | Each organization can have only one president |
| Must be student | Only STUDENT users can be presidents |
| Replaces existing | Assigning a new president replaces the old one |
| Admin only | Only ADMIN users can assign presidents |

### President Permissions

| Permission | Scope |
|------------|-------|
| Create activity | Only for their organization |
| Modify activity | Only activities they created |
| Publish activity | Only their organization's activities |
| Manage attendance | Only their organization's activities |
| Issue stamps | Only their organization's activities |

---

## Technical Implementation

### Service Layer

```python
# app/services/admin_service.py

async def create_organization(
    session: AsyncSession,
    org_data: OrganizationCreate,
    admin_id: str
) -> Organization:
    """
    Create a new organization.
    
    Raises:
        ConflictError: If organization name already exists
    """
    # Check for duplicate name
    existing = await session.exec(
        select(Organization).where(Organization.name == org_data.name)
    )
    if existing.first():
        raise ConflictError(f"Organization '{org_data.name}' already exists")
    
    org = Organization(
        name=org_data.name,
        description=org_data.description,
        created_by=admin_id
    )
    session.add(org)
    await session.commit()
    return org


async def assign_president(
    session: AsyncSession,
    org: Organization,
    student_user_id: str
) -> OrganizationRole:
    """
    Assign a student as president of an organization.
    
    Raises:
        NotFoundError: If student doesn't exist
        ValidationError: If user is not a student
    """
    # Get student record
    student = await session.exec(
        select(Student).where(Student.user_id == student_user_id)
    )
    student = student.first()
    if not student:
        raise NotFoundError("Student not found")
    
    # Remove existing president (if any)
    await session.exec(
        delete(OrganizationRole)
        .where(OrganizationRole.org_id == org.id)
        .where(OrganizationRole.role == "PRESIDENT")
    )
    
    # Create new president role
    role = OrganizationRole(
        student_id=student.id,
        org_id=org.id,
        role="PRESIDENT",
        assigned_by=admin_id
    )
    session.add(role)
    await session.commit()
    return role
```

### Dependency for Org Ownership

```python
# app/api/dependencies/auth.py

async def get_org_for_admin(
    org_id: int,
    admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> Organization:
    """
    Get organization and verify admin created it.
    
    Used for routes like:
    - GET /admin/organizations/{org_id}/president
    - POST /admin/organizations/{org_id}/president
    """
    org = await session.get(Organization, org_id)
    if not org:
        raise NotFoundError(f"Organization {org_id} not found")
    
    if org.created_by != admin.id:
        raise AuthorizationError("You can only manage organizations you created")
    
    return org
```

---

## Validations

### Organization Name

- Minimum 3 characters
- Maximum 64 characters
- Must be unique (case-insensitive)

### Student User ID

- Must be a valid UUID
- Must correspond to a STUDENT user
- User must have an associated Student record

---

## Error Responses

### 404 Not Found

Organization doesn't exist:
```json
{
  "detail": "Organization 99 not found"
}
```

Student doesn't exist:
```json
{
  "detail": "Student not found"
}
```

### 409 Conflict

Duplicate organization name:
```json
{
  "detail": "Organization 'Tech Club' already exists"
}
```

### 403 Forbidden

Admin trying to manage another admin's org:
```json
{
  "detail": "You can only manage organizations you created"
}
```

---

## Future Enhancements

1. **Multiple Roles**
   - Vice President
   - Secretary
   - Treasurer
   - Members

2. **Organization Settings**
   - Logo/avatar
   - Social media links
   - Contact information

3. **Activity Templates**
   - Recurring activities
   - Default session configurations

4. **Analytics**
   - Activity count per org
   - Registration statistics
   - Attendance rates

---

## Related Documentation

- [Authentication](./authentication.md)
- [Activities](./activities.md)
- [Admin API Reference](../api/admin.md)
