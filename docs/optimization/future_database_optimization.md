  Reviewing the database design document and brainstorming optimizations.

  ⬢ Read docs_earlier/ddesign_FINAL.md

  Reviewing the database design and brainstorming optimizations, focusing on the student-heavy workload.

  ⬢ Read docs_earlier/ddesign_FINAL.md


  Database design optimization review


  Critical issues


  1. ID type inconsistency

  • Problem: Mixed string and integer IDs across tables
    • USERS.id = string
    • STUDENTS.id = int, but STUDENTS.user_id = string FK
    • ORGANIZATIONS.id = int, but ORGANIZATIONS.created_by = string FK
    • ACTIVITIES.id = int, but ACTIVITIES.created_by = string FK
  • Impact: Joins are slower, index bloat, type confusion
  • Recommendation: Standardize on UUIDs (string) or integers. Prefer integers for PKs and use them consistently
    for FKs.


  2. USERS/STUDENTS separation overhead

  • Problem: Since most users are students, frequent joins are required
  • Current: USERS → STUDENTS join for most operations
  • Impact: Extra join on common paths
  • Options:
    • Option A: Merge into USERS with nullable student fields (denormalize)
    • Option B: Keep separate but add covering indexes
    • Option C: Add a materialized view for student queries


  3. Missing covering indexes

  • Problem: Many queries need to read additional columns after index lookup
  • Examples:
    • ACTIVITY_REGISTRATIONS.(student_id, status) should include activity_id, registered_at
    • STAMPS.(student_id, activity_id) should include earned_on, is_revoked
    • ATTENDANCE_CHECKS.(window_id, scanned_at) should include student_id


  High-impact optimizations


  4. Composite index column order

  • Current: ORGANIZATION_ROLES.(student_id, org_id, is_active)
  • Issue: If queries filter by org_id first, this index is less efficient
  • Recommendation: Add (org_id, role, is_active, student_id) for org member queries


  5. Partial indexes for active records

  • Problem: Many queries filter by is_active = true or status = 'ACTIVE'
  • Recommendation: Add partial indexes:


     1 │  CREATE INDEX idx_active_org_roles ON organization_roles(org_id, role) 
     2 │    WHERE is_active = true;
     3 │  
     4 │  CREATE INDEX idx_active_activities ON activities(org_id, start_date) 
     5 │    WHERE status IN ('PUBLISHED', 'ACTIVE');
     6 │  
     7 │  CREATE INDEX idx_active_registrations ON activity_registrations(activity_id) 
     8 │    WHERE status = 'REGISTERED';


  6. Student ID as primary identifier

  • Problem: STUDENTS has both id (int) and student_id (string UK)
  • Observation: Most queries likely use student_id
  • Recommendation:
    • Use student_id as PK, or
    • Ensure all student FKs reference student_id consistently


  7. Waitlist position management

  • Problem: REGISTRATION_WAITLIST.position requires updates on promotion
  • Impact: Lock contention and updates on every promotion
  • Recommendation:
    • Use joined_at timestamp for ordering (no position field)
    • Or use a sequence/gap-tolerant approach
    • Add index: (activity_id, joined_at) for ordering


  Medium-impact optimizations


  8. Archive/historical data strategy

  • Problem: No clear archival plan for old activities/attendance
  • Impact: Tables grow, queries slow
  • Recommendation:
    • Add archived_at timestamp
    • Consider partitioning by year/month for ATTENDANCE_CHECKS
    • Archive old activities to a separate table


  9. QR token lookup optimization

  • Problem: ATTENDANCE_WINDOWS.qr_token needs fast lookups during scans
  • Recommendation:
    • Ensure unique index (already planned)
    • Consider hash index if supported
    • Add (qr_token, is_active, closes_at) composite index


  10. Stamp rule dependency traversal

  • Problem: STAMP_RULES.dependent_on_rule_id creates recursive queries
  • Impact: Multiple queries or recursive CTEs
  • Recommendation:
    • Add a closure table for rule dependencies
    • Or cache rule dependency chains in application layer
    • Add index: (activity_id, dependent_on_rule_id)


  11. Registration count queries

  • Problem: Counting registrations per activity is expensive
  • Recommendation:
    • Add registration_count to ACTIVITIES (denormalized)
    • Update via triggers or application logic
    • Index: (activity_id, status) covering index


  12. Missing indexes for common queries

  • Add:
    • USERS.(user_type, is_active) for admin queries
    • ACTIVITIES.(registration_open, registration_close) for registration window queries
    • ATTENDANCE_CHECKS.(student_id, scanned_at DESC) for student attendance history
    • STAMPS.(student_id, earned_on DESC) for recent stamps


  Design pattern improvements


  13. Soft delete consistency

  • Problem: Inconsistent soft delete patterns
    • USERS has is_active
    • ORGANIZATIONS has is_active
    • ORGANIZATION_ROLES has is_active + deactivated_at
    • STAMPS/CERTIFICATES have is_revoked
  • Recommendation: Standardize on is_active + deactivated_at pattern, or use a single deleted_at timestamp


  14. Timestamp consistency

  • Problem: Some tables have created_at, some don't
  • Missing: ACTIVITY_REGISTRATIONS.created_at (has registered_at), REGISTRATION_WAITLIST.created_at (has
    joined_at)
  • Recommendation: Standardize on created_at/updated_at for all tables


  15. Admin-specific optimizations

  • Since admins are few:
    • Consider a separate ADMINS table with extended permissions
    • Or add admin_permissions JSONB to USERS (only populated for admins)
    • Index: (user_type) WHERE user_type = 'ADMIN' partial index


  Query pattern optimizations


  16. Activity listing queries

  • Common query: "Show me upcoming activities I can register for"
  • Current: Requires multiple filters
  • Recommendation: Add computed index:


     1 │  CREATE INDEX idx_registerable_activities 
     2 │    ON activities(org_id, registration_close, start_date) 
     3 │    WHERE status IN ('PUBLISHED', 'ACTIVE') 
     4 │      AND registration_open <= NOW() 
     5 │      AND registration_close >= NOW();


  17. Student dashboard queries

  • Common: "My registrations, attendance, stamps, certificates"
  • Recommendation: Consider a materialized view or denormalized summary table:


     1 │  CREATE MATERIALIZED VIEW student_dashboard_summary AS
     2 │  SELECT 
     3 │    student_id,
     4 │    COUNT(DISTINCT activity_id) FILTER (WHERE status = 'REGISTERED') as active_registrations,
     5 │    COUNT(DISTINCT stamp_rule_id) as total_stamps,
     6 │    COUNT(DISTINCT certificate_id) as total_certificates
     7 │  FROM ...


  18. Attendance window active status

  • Problem: ATTENDANCE_WINDOWS.is_active + time-based opens_at/closes_at
  • Recommendation: Computed column or index:


     1 │  CREATE INDEX idx_active_windows 
     2 │    ON attendance_windows(session_id, window_number) 
     3 │    WHERE is_active = true 
     4 │      AND opens_at <= NOW() 
     5 │      AND closes_at >= NOW();


  Data type optimizations


  19. Enum storage

  • Problem: Storing enums as strings uses more space
  • Recommendation: Use database ENUM types or small integers with lookup tables
  • Impact: Smaller indexes, faster comparisons


  20. Text field indexing

  • Problem: ACTIVITIES.title, ACTIVITIES.description may need search
  • Recommendation:
    • Add full-text search index if search is needed
    • Or use title in composite indexes if filtered frequently


  Summary priority list

  Must fix:
  1. ID type consistency (string vs int)
  2. USERS/STUDENTS join optimization
  3. Composite index column ordering
  4. Missing covering indexes

  Should fix:
  5. Partial indexes for active records
  6. Waitlist position management
  7. Registration count denormalization
  8. Missing common query indexes

  Nice to have:
  9. Archive strategy
  10. Materialized views for dashboards
  11. Soft delete standardization
  12. Timestamp consistency

  The design is solid, but these changes will improve performance as the student user base grows. Focus first on ID
   consistency and reducing the USERS/STUDENTS join overhead.
