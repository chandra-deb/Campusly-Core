# Users & Student Profiles

## Summary
The system uses a strictly segregated approach separating authentication data (Users) from domain-specific university data (Students). Every person who logs into the system is a `User`, but only those designated as students have an associated `Student` profile.

## Problem
In many legacy systems, authentication credentials (email, password) are heavily mixed with business data (student ID, department, year). This creates rigid structures that make it difficult to add non-student users (like University Admins) or handle students who eventually graduate but need to retain login access.

## Solution
We solve this using a one-to-one mapping between a core base `User` model and a domain-specific `Student` model. 

- **User Model (`users`)**: Handles pure authentication and high-level identity (Email, Password Hash, UUID, Name, `user_type`).
- **Student Model (`students`)**: Holds university-specific metadata (Student ID, Department, Year, Phone). It references the `User` via `user_id`.

## User Flow

1. **Registration Flow (Student)**:
   - A new student signs up.
   - The system creates a `User` record with `user_type = STUDENT`.
   - The system immediately creates an associated `Student` record linked to the `User` profile.
2. **Registration Flow (Admin)**:
   - An admin account is provisioned.
   - The system creates a `User` record with `user_type = ADMIN`.
   - No `Student` record is created.
3. **Profile Access**:
   - Students access their data exclusively via the `/me` namespace endpoints, automatically identifying them via their JWT token and fetching their specific `Student` relationship.
   - Students can view their activity registrations, participation history, and volunteer assignments without ever passing their student ID in the URL.

## Technical Details

### Database Architecture
- **Table `users`**:
  - `id`: UUID (Primary Key, securely maps to authentication tokens).
  - `user_type`: Enum (`ADMIN`, `STUDENT`) defining raw system permissions.
- **Table `students`**:
  - `id`: Integer (Internal Primary Key).
  - `user_id`: Foreign Key referencing `users.id` with a `CASCADE` delete constraint.
  - `student_id`: String (University-issued ID wrapper).
  - **Constraints**: Both `user_id` and `student_id` have `UNIQUE` indexes to prevent duplicate identity mapping.

### Dependency Injection (Security)
The application uses strict dependency injection in `app/api/dependencies/auth.py` to enforce profile access:
- `get_student_profile`: Verifies the JWT, looks up the `User`, ensures `user_type == STUDENT`, and securely fetches the `Student` relationship.

## Future Considerations
- **Device Binding**: Adding mechanisms to bind a device to a specific `Student` profile to prevent QR attendance fraud (e.g., passing phones to friends).
- **Graduation State**: Adding an `ALUMNI` state for users who should retain past certificate access but shouldn't be able to register for active undergraduate activities.
