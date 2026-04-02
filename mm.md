Based on the complexity of your current codebase in app, you have an excellent foundation with `database.md`, `activity-registration.md`, and `attendance.md`. However, there are **5 major architectural components** currently missing dedicated documentation.

Here is the breakdown of what is still needed, ranked by priority:

### 🔴 High Priority (Core System Workflows)

1. **Role-Based Access Control (RBAC) & Identity Workflow (`rbac-and-identity.md`)**
   * **Why it's needed:** The system heavily relies on `User` vs `Student` vs `President` vs `Admin`.
   * **What it should cover:** The difference between global roles and organization-scoped roles (`organization_role.py`), how the hierarchical permission dependencies work in auth.py, and how organization ownership is verified.

2. **Team Registration Logic (`team-registration.md`)**
   * **Why it's needed:** You have `team.py`, `registration_track.py`, and `team_registration_service.py`. Solo registration is well documented, but team registration is highly complex.
   * **What it should cover:** The lifecycle of creating a team, generating team invite codes, capacity limits (e.g., minimum and maximum team sizes), and how `member_invite_service.py` handles pending invites.

3. **Volunteer & Shift Management System (`volunteer-system.md`)**
   * **Why it's needed:** You've built a robust scanner delegation system via `session_volunteer.py`, `volunteer_scan_log.py`, and `volunteer_service.py`.
   * **What it should cover:** How regular students are elevated to "Volunteer" status for specific sessions, the capabilities they get (scanning QR codes on behalf of the President), and how scan logs are traced back to the volunteer for security.

### 🟡 Medium Priority (Asynchronous & Post-Activity Systems)

4. **Background Jobs & Waitlist Engine (`background-jobs.md`)**
   * **Why it's needed:** The system utilizes `scheduler_service.py`, `registration_waitlist.py`, and various background tasks.
   * **What it should cover:** How APScheduler operates in FastAPI, how the waitlist automatically promotes students when spots open up, and how long-running tasks like `email_service.py` (verification emails) are handled without blocking the main thread.

5. **Stamp & Certificate Engine (`stamps-and-certificates.md`)**
   * **Why it's needed:** `stamp.py`, `stamp_rule.py`, and `certificate.py` represent the ultimate visual payoff for the students' attendance.
   * **What it should cover:** The rules engine (how hitting X attendance windows equals Y stamps/certificates), manual vs. automatic issuance, and the data structures used to verify certificate authenticity.

---

### How to proceed?
Would you like to start creating any of these? I can invoke the **Technical Doc Writer** agent to systematically read through related models/services and generate a comprehensive architecture document (including Mermaid diagrams/flowcharts) for any of these topics. 1 of these components right now. Let me know which one sounds like the best starting point!