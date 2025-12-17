As of now if I don't add any sessions I can  not publish activity But If I add then I can publish....But the problem is I haven't add any stump rules yet...
I have to fix this...so that president can publish activity only if all the details are provided...ofcourse except attendence window...haha

---

## Future Improvements / Roadmap

### Database Constraints

1. **Unique President per Organization Constraint**
   - **Issue**: Currently, a student can technically be assigned as president of multiple organizations (no unique constraint on `student_id + role` in `organization_roles` table)
   - **Business Rule**: A student should only be president of ONE organization at a time
   - **Solution**: Add a partial unique index or application-level validation
   - **SQL Migration (when ready)**:
     ```sql
     CREATE UNIQUE INDEX idx_one_president_per_student 
     ON organization_roles (student_id) 
     WHERE role = 'PRESIDENT' AND is_active = true;
     ```
   - **Priority**: Medium (current workaround: trust the admin to not assign multiple presidencies)

### API Design

2. **Role-specific API prefixes** (Optional future enhancement)
   - Consider `/president/*` routes for cleaner API separation
   - Currently using role checks within existing endpoints
   - Note: This would mean more endpoints but cleaner separation of concerns

### Role System

3. **Future Roles**: Organizer, Volunteer (per-organization)
   - These roles are NOT yet implemented
   - Will be added to `OrgRole` enum when needed
   - Consider different permission levels for each role



#Unprocessable content when trying to create stump rule(specifics)