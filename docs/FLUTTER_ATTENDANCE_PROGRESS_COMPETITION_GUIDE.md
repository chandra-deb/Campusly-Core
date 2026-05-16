# Frontend Migration Guide: Competition Info in Attendance Progress

## Overview
The backend has updated the Attendance Progress endpoint to include competition-related information for activities. This allows the frontend to easily determine if an activity is a competition and what platform it requires, directly from the progress view, without having to fetch the main activity details again.

## Affected Endpoint
`GET /activities/{activity_id}/progress`

## Schema Changes (`AttendanceProgressResponse`)

Two new fields have been added to the root of the response:
- `is_competition` (bool): `true` if this activity is a competition, `false` otherwise.
- `required_platform` (String?): The platform required for the competition (e.g., `"HACKERRANK"`, `"LEETCODE"`, `"CODECHEF"`). This will be `null` if the activity is not a competition or if no specific platform is required.

### JSON Payload Example

**Before:**
```json
{
  "activity_id": 123,
  "activity_title": "Annual Hackathon",
  "sessions": [...],
  "summary": {...},
  "stamp_status": {...}
}
```

**After:**
```json
{
  "activity_id": 123,
  "activity_title": "Annual Hackathon",
  "is_competition": true,
  "required_platform": "HACKERRANK",
  "sessions": [...],
  "summary": {...},
  "stamp_status": {...}
}
```

## Flutter/Dart Model Updates

You will need to update your Dart model corresponding to `AttendanceProgressResponse`:

```dart
class AttendanceProgressResponse {
  final int activityId;
  final String activityTitle;
  
  // NEW FIELDS
  final bool isCompetition;
  final PlatformType? requiredPlatform; 
  
  final List<SessionAttendanceDetail> sessions;
  final AttendanceSummary summary;
  final StudentStampStatus? stampStatus;

  AttendanceProgressResponse({
    required this.activityId,
    required this.activityTitle,
    this.isCompetition = false,
    this.requiredPlatform,
    required this.sessions,
    required this.summary,
    this.stampStatus,
  });

  factory AttendanceProgressResponse.fromJson(Map<String, dynamic> json) {
    return AttendanceProgressResponse(
      activityId: json['activity_id'],
      activityTitle: json['activity_title'],
      
      // PARSE NEW FIELDS
      isCompetition: json['is_competition'] ?? false,
      requiredPlatform: json['required_platform'] != null 
          ? PlatformTypeExtension.fromString(json['required_platform']) 
          : null,
          
      sessions: List<SessionAttendanceDetail>.from(
          json['sessions'].map((x) => SessionAttendanceDetail.fromJson(x))),
      summary: AttendanceSummary.fromJson(json['summary']),
      stampStatus: json['stamp_status'] != null 
          ? StudentStampStatus.fromJson(json['stamp_status']) 
          : null,
    );
  }
}
```

*Note: Make sure your `PlatformType` enum has the corresponding values (HACKERRANK, LEETCODE, CODEFORCES, CODECHEF, etc.) depending on what is defined in the system.*

## UI Implications
- You can now display competition-specific UI elements (like "Required Platform: HackerRank") directly on the student's attendance progress screen.
- **Fetching the score:** When you receive `is_competition: true`, you can fetch the student's actual score/rank by making a secondary GET request to the new endpoint `GET /activities/{activity_id}/my-competition-result`. This keeps the API responses lightweight.
- You can use the `is_competition` flag to toggle visibility of platform requirement warnings or special competition leaderboards if needed in the future.
