# Feature: Competition Registration & Platform Requirements

## Summary
The Competition Registration feature enforces that students link external platform handles (e.g., Codeforces, LeetCode) to their CAMS profile *before* registering for any activity that demands it.

## Problem
Competition activities often track results using an external platform handle. During high-concurrency registration (where thousands of students might fight for 50 spots in milliseconds), the backend relies entirely on a Redis+Lua fast-path to prevent deadlocks.
Accepting the handle directly inside the registration flow forces the backend to perform synchronous database upserts to check uniqueness or save the profile. This breaks the "Zero-DB" optimization logic, causing server bottlenecking.

## Solution
1. **Ahead-of-time Profile Setup**: Students must define their `CompetitionProfile` within the `/me/competition-profiles` settings before registration opens.
2. **Caching for Fast-Path Validation**: The `StudentService` writes each verified handle into a Redis cache `student:{id}:platforms`.
3. **Registration Pre-flight Check**: The `register_atomic` service uses a sub-millisecond Redis `hexists` check to verify if the student possesses the required platform profile. If not, it drops the request instantly with a `400 ValidationError`.

## User Flow
1. **Activity Discovery**: A student opens an activity details page.
2. **Frontend Check**: The frontend sees that `required_platform_for_competition = "HACKERRANK"` is present in the `ActivityDetailResponse` and the `activity:{id}:details` cache.
3. **UX Branch**:
    - **Missing Profile**: The frontend blocks the "Register" button and displays a badge: "Link your HackerRank account to register". Clicking it redirects to profile settings.
    - **Existing Profile**: The "Register" button is enabled.
4. **Link Account (If Missing)**: The student submits their HackerRank handle to `POST /me/competition-profiles`. The backend saves it to Postgres and caches it in Redis. If another student already holds that handle on HackerRank, they get a `409 Conflict`.
5. **Registration Submit**: The student clicks "Register". The `POST /activities/{id}/register` endpoint validates against the student's Redis hash (zero DB calls) and proceeds to atomic registration.

## Technical Details
- **Enums**: `PlatformType` strongly types all platforms (`HACKERRANK`, `LEETCODE`, `CODEFORCES`, `CODECHEF`, `CUSTOM`).
- **Database Indexing**: The `competition_profiles` table contains a unique composite index on `(platform, handle)` to prevent handle theft.
- **Background Workers**: The registration worker simply bridges the `ActivityRegistration` table to the student ID, which implicitly maps to the existing platform profile without any extra synchronization logic needed.

## Future Considerations
- Implement OAuth or manual challenge/response validation to verify that students actually own the handle they are claiming. Currently, they provide their own handles on an honor basis.
