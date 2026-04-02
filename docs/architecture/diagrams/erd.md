# ERD Diagram

This document is the diagram entry point referenced by architecture indexes.

For complete table definitions, constraints, and enum details, see:

- [../database.md](../database.md)

## High-Level Relationships

- User to Student: one-to-one
- Student to OrganizationRole: one-to-many
- Organization to Activity: one-to-many
- Activity to ActivitySession: one-to-many
- ActivitySession to AttendanceWindow: one-to-many
- AttendanceWindow to AttendanceCheck: one-to-many
- Activity to ActivityRegistration: one-to-many
- Activity to RegistrationWaitlist: one-to-many
- Activity to RegistrationTrack: one-to-many
- RegistrationTrack to Team: one-to-many
- Team to TeamMember: one-to-many
- ActivitySession to SessionVolunteer: one-to-many
- SessionVolunteer to VolunteerScanLog: one-to-many
