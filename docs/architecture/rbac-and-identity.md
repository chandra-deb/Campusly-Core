# Role-Based Access Control (RBAC) & Identity Workflow

## Summary

The Campus Activity Management System (CAMS) leverages a two-tiered identity and role-based access control (RBAC) architecture. Authentication and authorization verify users at two boundaries: **System-level (Global Roles)** and **Context-level (Organization-Scoped Roles)**. Fast and secure permission checks are strictly enforced through FastAPI's robust dependency injection framework, keeping complex business logic out of the route handlers.

## Why This Architecture Exists

A standard single-table user system (e.g., just `users` where everyone is an Admin or User) is insufficient for a multi-tenant university environment. This architecture was explicitly designed to solve several domain problems:

1. **Separation of Authentication vs. Domain Identity:** A person logging in (the `User`) is functionally distinct from their presence as a university entity (the `Student`). Separating these tables allows us to handle auth protocols (passwords, JWTs, password resets) without polluting the student profile, which contains rigid university data (department, student ID, year).
2. **Context-Specific Authority:** A student might be the `PRESIDENT` of the "Tech Club" but a regular `MEMBER` (or not even affiliated) with the "Business Society". Adding an `is_president` flag to the `Student` table would give them global permissions to modify *any* club. The `organization_roles` mapping resolves this by scoping their authority strictly to specific `org_id` bounds.
3. **Route Security via Dependency Injection:** By modeling roles relationally, we can secure endpoints using FastAPI's dependency injection (`Depends()`). Instead of scattering `if user.role != PRESIDENT:` across 50 route handlers, the route signature itself guarantees that any user making it to the business logic already possesses the correct role for the specific parameterized organization.

---

## Data Model

```mermaid
erDiagram
    User ||--o| Student : "1:1 (user_id)"
    User ||--o{ Organization : "1:N (created_by)"
    Organization ||--o{ OrganizationRole : "1:N"
    Student ||--o{ OrganizationRole : "1:N"

    User {
        string id PK "UUID"
        string email
        string password_hash
        string name
        enum user_type "ADMIN | STUDENT"
        boolean is_active
    }
    
    Organization {
        int id PK
        string name
        string description
        string logo_url
        string created_by FK "Admin User UUID"
        boolean is_active
    }
    
    Student {
        int id PK
        string user_id FK "UUID"
        string student_id "University ID"
        enum department
        int year
        string phone
    }
    
    OrganizationRole {
        int id PK
        int org_id FK
        int student_id FK
        string assigned_by FK "Admin User UUID"
        enum role "PRESIDENT | VICE_PRESIDENT | MEMBER"
        boolean is_active
    }
```

## Constraints & Indexes

| Table | Constraint / Index | Purpose |
|-------|--------------------|---------|
| `users` | UNIQUE(`email`) | Prevents duplicate accounts |
| `students` | UNIQUE(`user_id`) | Enforces 1:1 relationship with `users` |
| `students` | UNIQUE(`student_id`) | Prevents duplicate university IDs |
| `organizations` | UNIQUE(`name`) | Enforces unique organization names |
| `organization_roles` | Index(`student_id`, `org_id`, `is_active`) | Fast lookup for a student's active role in a specific org |
| `organization_roles` | Index(`org_id`, `role`, `is_active`) | Fast lookup for all active Presidents/Roles in an org |

---

## 1. Identity Models

The core of the identity system separates login credentials and basic properties from domain-specific profiles.

### The `User` Model
The `User` model (`app/models/user.py`) handles all foundational authentication concerns and base identity.
*   **Purpose**: Credentials, global identity, and account lifecycle.
*   **Key Fields**: `id` (UUID), `email`, `password_hash`, `name`, `user_type`, and `is_active`.
*   **Relationship**: Links securely to one global system role via `user_type` (either `ADMIN` or `STUDENT`). 
*   **Note**: Any individual logging into CAMS is legally a `User` first.

### The `Student` Model
The `Student` model (`app/models/student.py`) contains university-specific details and forms the core of application behavior for the majority of the user base.
*   **Purpose**: Domain-specific demographic data and relationship mapping.
*   **Key Fields**: `user_id` (foreign key to `User`), `student_id` (University ID), `department`, `year`.
*   **Relationship**: Acts as the pivot point connecting a `User` account to their registrations, attendance records, earned stamps, team memberships, and—most importantly—organization roles. This provides a strict separation between *who you are in the system* and *what you do at the university*.

---

## 2. Global Roles vs. Organization-Scoped Roles

CAMS distinguishes clearly between overarching system permissions and targeted authority within an organization.

### Global Roles (`User.user_type`)
Assigned at the `User` level via the `UserType` enum. 
*   **`ADMIN`**: Represents University Administrators. In the current codebase, organization management is **owner-scoped**: an admin can manage organizations and assign presidents only for organizations they created (`org.created_by == current_user.id`). Admin-only capabilities remain system-level, but organization write access is not cross-admin global.
*   **`STUDENT`**: Represents an everyday user. A `STUDENT` can browse activities, register, generate QR codes for attendance, and earn certificates. 

### Organization-Scoped Roles (`organization_role.py`)
This is the **Context-level boundary**, bridging the gap between a standard `STUDENT` and an elevated `PRESIDENT`. 
*   **The Problem:** We cannot use a global `PRESIDENT` role because a user should only have authority over their *own* assigned organization, not universally across the Campus.
*   **The Solution:** The `OrganizationRole` model securely links a `Student` to an `Organization` with a specific `OrgRole` (e.g., `PRESIDENT`, `VICE_PRESIDENT`, or `MEMBER`).
*   **Behavior**: A student verified as an organization's `PRESIDENT` is granted scoped permissions—such as creating drafts, publishing activities, and generating attendance sessions—**only** for the specific `org_id` context.

---

## 3. Permission Dependency Injection Workflow

We enforce RBAC comprehensively at the route definition layer natively using FastAPI's `Depends()`. 

The central workflows live inside `app/api/dependencies/auth.py` and `app/api/dependencies/activities.py`.

### Core Workflow Pattern
1.  **Token Extraction**: `get_current_user` extracts and verifies the JWT Bearer Token, returning the active `User` account.
2.  **Global Verification**: Specialized wrappers like `require_student` or `require_admin` sit on top of `get_current_user` to ensure the requester possesses the correct base capability.
3.  **Profile Stitching**: Dependencies like `get_student_profile` chain automatically off `require_student` to load domain contexts efficiently and provide the `Student` object directly to the handlers.
4.  **Context Verification (The "President Check")**: Specific context checks like `require_president_of_org` take the parsed `Student`, look up the `org_id` route parameter, and verify an active `OrganizationRole` exists before hitting the endpoint logic. If verification fails, a strict `403 Forbidden` (`AuthorizationError`) is raised instantly, keeping endpoints thin.

### Activity Permission Constraints
When working directly with resources rather than standard route hierarchies, we use helper classes like `ActivityPermissionVerifier` (`app/api/dependencies/activities.py`). 
This injects a self-aware helper that automatically accepts Admins (via global override) but forces Students to pass targeted `OrganizationRole` checks mapped against the internal `activity.org_id` belonging to the specific activity being modified.

---

## 4. Verifying Ownership and Constraints

The security model checks strictly for ownership before granting resource access to prevent horizontal escalation.

*   **For Admins (`get_org_for_admin`)**: Used to ensure that while an ADMIN can manage an organization, they must be the *creator and owner* of that specific organization (`org.created_by == current_user.id`).
*   **For Presidents (`require_president_of_org`)**: Queries the database to strictly ensure `student.id` + `org_id` + `OrgRole.PRESIDENT` + `is_active == True` is a complete match. By validating these claims as dependencies natively in the route signature, an unauthorized user literally cannot execute the body of an API request.

This owner-scoped admin boundary is the current source-of-truth behavior for organization-specific admin operations.

---

## 5. Authentication and Authorization Flow

The typical flow for a restricted resource (e.g., a President updating an Activity) leverages dependency chains natively before activating the service logic.

```mermaid
sequenceDiagram
    participant Client
    participant FastAPI Router
    participant Auth Dependency (get_current_user)
    participant Role Dependency (require_student)
    participant Context Dependency (ActivityVerifier)
    participant DB
    participant Service Layer

    Client->>FastAPI Router: PATCH /activities/{id} (JWT Token)
    
    %% Base Authentication
    FastAPI Router->>Auth Dependency (get_current_user): Extract & Verify Token
    Auth Dependency (get_current_user)->>DB: Get User by ID
    DB-->>Auth Dependency (get_current_user): User Record
    Auth Dependency (get_current_user)-->>FastAPI Router: User Object
    
    %% Global Role Check
    FastAPI Router->>Role Dependency (require_student): Verify user_type == STUDENT
    Role Dependency (require_student)-->>FastAPI Router: Confirmed Student
    
    %% Contexted Permissions Logic
    FastAPI Router->>Context Dependency (ActivityVerifier): Verify Modification Permission for {id}
    Context Dependency (ActivityVerifier)->>DB: Fetch Activity & Student Profile
    DB-->>Context Dependency (ActivityVerifier): Activity + Student
    Context Dependency (ActivityVerifier)->>DB: Check OrganizationRole (student.id, activity.org_id, PRESIDENT)
    
    alt Role Valid
        DB-->>Context Dependency (ActivityVerifier): Valid Role found
        Context Dependency (ActivityVerifier)-->>FastAPI Router: Provide Activity Object
        FastAPI Router->>Service Layer: Execute Business Logic
        Service Layer-->>FastAPI Router: Updated Activity Schema
        FastAPI Router-->>Client: 200 OK (Updated Resource)
    else Role Invalid / Not President of Org
        DB-->>Context Dependency (ActivityVerifier): No Match / Null
        Context Dependency (ActivityVerifier)-->>FastAPI Router: Raise AuthorizationError
        FastAPI Router-->>Client: 403 Forbidden
    end
```