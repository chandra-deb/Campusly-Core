# Flutter Implementation Guide: Session Attendance Stats

This guide helps the Flutter team implement the **Session Stats** feature, which shows aggregate attendance statistics for all windows within a session.

## API Endpoint

```
GET /api/attendance/activities/{activity_id}/sessions/{session_id}/stats
```

### Authentication
- Requires JWT Bearer token
- User must be **president** of the organization that owns the activity

### Path Parameters
| Parameter | Type | Description |
|-----------|------|-------------|
| `activity_id` | int | The activity ID |
| `session_id` | int | The session ID |

### Response (200 OK)

```json
{
    "session_id": 89,
    "session_number": 1,
    "session_date": "2026-01-07",
    "location": "Load Test Hall",
    "start_time": "2026-01-07T09:51:31.117939Z",
    "end_time": "2026-01-07T11:51:31.117939Z",
    "activity_id": 91,
    "activity_name": "Load Test QR Attendance",
    "total_registered": 150,
    "total_windows": 1,
    "completion_stats": {
        "completed_all": 150,
        "completed_partial": 0,
        "completed_none": 0
    },
    "windows": [
        {
            "window_id": 25,
            "window_number": 1,
            "opens_at": "2026-01-07T09:51:31.138406Z",
            "closes_at": "2026-01-07T10:01:31.138406Z",
            "is_active": false,
            "is_expired": true,
            "total_scanned": 150,
            "scan_percentage": 100.0
        }
    ]
}
```

### Error Responses

| Status | Condition |
|--------|-----------|
| 401 | Not authenticated |
| 403 | Not president of the organization |
| 404 | Activity or session not found |
| 404 | Session doesn't belong to the activity |

---

## Dart Models

### SessionCompletionStats
```dart
import 'package:freezed_annotation/freezed_annotation.dart';

part 'session_completion_stats.freezed.dart';
part 'session_completion_stats.g.dart';

@freezed
class SessionCompletionStats with _$SessionCompletionStats {
  const factory SessionCompletionStats({
    @JsonKey(name: 'completed_all') required int completedAll,
    @JsonKey(name: 'completed_partial') required int completedPartial,
    @JsonKey(name: 'completed_none') required int completedNone,
  }) = _SessionCompletionStats;

  factory SessionCompletionStats.fromJson(Map<String, dynamic> json) =>
      _$SessionCompletionStatsFromJson(json);
}
```

### WindowSummary
```dart
import 'package:freezed_annotation/freezed_annotation.dart';

part 'window_summary.freezed.dart';
part 'window_summary.g.dart';

@freezed
class WindowSummary with _$WindowSummary {
  const factory WindowSummary({
    @JsonKey(name: 'window_id') required int windowId,
    @JsonKey(name: 'window_number') required int windowNumber,
    @JsonKey(name: 'opens_at') required DateTime opensAt,
    @JsonKey(name: 'closes_at') required DateTime closesAt,
    @JsonKey(name: 'is_active') required bool isActive,
    @JsonKey(name: 'is_expired') required bool isExpired,
    @JsonKey(name: 'total_scanned') required int totalScanned,
    @JsonKey(name: 'scan_percentage') required double scanPercentage,
  }) = _WindowSummary;

  factory WindowSummary.fromJson(Map<String, dynamic> json) =>
      _$WindowSummaryFromJson(json);
}

extension WindowSummaryX on WindowSummary {
  /// Returns a color based on scan percentage
  Color get statusColor {
    if (scanPercentage >= 80) return Colors.green;
    if (scanPercentage >= 50) return Colors.orange;
    return Colors.red;
  }
  
  /// Human-readable window status
  String get statusText {
    if (isActive) return 'Active';
    if (isExpired) return 'Closed';
    return 'Upcoming';
  }
}
```

### SessionAttendanceStats
```dart
import 'package:freezed_annotation/freezed_annotation.dart';

part 'session_attendance_stats.freezed.dart';
part 'session_attendance_stats.g.dart';

@freezed
class SessionAttendanceStats with _$SessionAttendanceStats {
  const factory SessionAttendanceStats({
    @JsonKey(name: 'session_id') required int sessionId,
    @JsonKey(name: 'session_number') required int sessionNumber,
    @JsonKey(name: 'session_date') required DateTime sessionDate,
    required String location,
    @JsonKey(name: 'start_time') DateTime? startTime,
    @JsonKey(name: 'end_time') DateTime? endTime,
    @JsonKey(name: 'activity_id') required int activityId,
    @JsonKey(name: 'activity_name') required String activityName,
    @JsonKey(name: 'total_registered') required int totalRegistered,
    @JsonKey(name: 'total_windows') required int totalWindows,
    @JsonKey(name: 'completion_stats') required SessionCompletionStats completionStats,
    required List<WindowSummary> windows,
  }) = _SessionAttendanceStats;

  factory SessionAttendanceStats.fromJson(Map<String, dynamic> json) =>
      _$SessionAttendanceStatsFromJson(json);
}

extension SessionAttendanceStatsX on SessionAttendanceStats {
  /// Overall attendance rate across all windows
  double get overallAttendanceRate {
    if (totalRegistered == 0 || totalWindows == 0) return 0.0;
    return (completionStats.completedAll / totalRegistered) * 100;
  }
  
  /// Percentage who completed at least one window
  double get partialAttendanceRate {
    if (totalRegistered == 0) return 0.0;
    final attended = completionStats.completedAll + completionStats.completedPartial;
    return (attended / totalRegistered) * 100;
  }
  
  /// Total students who scanned at least once
  int get totalWithAnyAttendance {
    return completionStats.completedAll + completionStats.completedPartial;
  }
}
```

---

## Repository Layer

```dart
import 'package:dio/dio.dart';

class AttendanceRepository {
  final Dio _dio;
  
  AttendanceRepository(this._dio);

  /// Get aggregate attendance stats for a session
  Future<SessionAttendanceStats> getSessionStats({
    required int activityId,
    required int sessionId,
  }) async {
    final response = await _dio.get(
      '/api/attendance/activities/$activityId/sessions/$sessionId/stats',
    );
    return SessionAttendanceStats.fromJson(response.data);
  }
}
```

---

## Riverpod Providers

### Provider Definition
```dart
import 'package:riverpod_annotation/riverpod_annotation.dart';

part 'session_stats_provider.g.dart';

/// Parameter class for session stats
class SessionStatsParams {
  final int activityId;
  final int sessionId;
  
  const SessionStatsParams({
    required this.activityId,
    required this.sessionId,
  });
  
  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SessionStatsParams &&
          activityId == other.activityId &&
          sessionId == other.sessionId;
  
  @override
  int get hashCode => Object.hash(activityId, sessionId);
}

@riverpod
Future<SessionAttendanceStats> sessionStats(
  SessionStatsRef ref,
  SessionStatsParams params,
) async {
  final repository = ref.watch(attendanceRepositoryProvider);
  return repository.getSessionStats(
    activityId: params.activityId,
    sessionId: params.sessionId,
  );
}
```

### Usage in Widget
```dart
class SessionStatsScreen extends ConsumerWidget {
  final int activityId;
  final int sessionId;
  
  const SessionStatsScreen({
    super.key,
    required this.activityId,
    required this.sessionId,
  });
  
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final statsAsync = ref.watch(
      sessionStatsProvider(
        SessionStatsParams(activityId: activityId, sessionId: sessionId),
      ),
    );
    
    return Scaffold(
      appBar: AppBar(title: const Text('Session Attendance')),
      body: statsAsync.when(
        data: (stats) => SessionStatsContent(stats: stats),
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, stack) => Center(
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              const Icon(Icons.error_outline, size: 48, color: Colors.red),
              const SizedBox(height: 16),
              Text('Failed to load stats: $error'),
              const SizedBox(height: 16),
              ElevatedButton(
                onPressed: () => ref.invalidate(
                  sessionStatsProvider(
                    SessionStatsParams(activityId: activityId, sessionId: sessionId),
                  ),
                ),
                child: const Text('Retry'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
```

---

## UI Components

### Session Stats Content
```dart
class SessionStatsContent extends StatelessWidget {
  final SessionAttendanceStats stats;
  
  const SessionStatsContent({super.key, required this.stats});
  
  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: () async {
        // Invalidate provider to refresh
      },
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // Session Header Card
          SessionHeaderCard(stats: stats),
          const SizedBox(height: 16),
          
          // Completion Stats Summary
          CompletionStatsCard(stats: stats),
          const SizedBox(height: 16),
          
          // Windows List
          Text(
            'Attendance Windows',
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const SizedBox(height: 8),
          ...stats.windows.map((window) => WindowSummaryTile(
            window: window,
            totalRegistered: stats.totalRegistered,
            onTap: () {
              // Navigate to detailed window stats
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => WindowStatsScreen(
                    activityId: stats.activityId,
                    windowId: window.windowId,
                  ),
                ),
              );
            },
          )),
        ],
      ),
    );
  }
}
```

### Session Header Card
```dart
class SessionHeaderCard extends StatelessWidget {
  final SessionAttendanceStats stats;
  
  const SessionHeaderCard({super.key, required this.stats});
  
  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              stats.activityName,
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                const Icon(Icons.calendar_today, size: 16),
                const SizedBox(width: 8),
                Text('Session ${stats.sessionNumber} - ${DateFormat.yMMMd().format(stats.sessionDate)}'),
              ],
            ),
            const SizedBox(height: 4),
            Row(
              children: [
                const Icon(Icons.location_on, size: 16),
                const SizedBox(width: 8),
                Text(stats.location),
              ],
            ),
            if (stats.startTime != null && stats.endTime != null) ...[
              const SizedBox(height: 4),
              Row(
                children: [
                  const Icon(Icons.access_time, size: 16),
                  const SizedBox(width: 8),
                  Text(
                    '${DateFormat.jm().format(stats.startTime!)} - ${DateFormat.jm().format(stats.endTime!)}',
                  ),
                ],
              ),
            ],
            const Divider(height: 24),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceAround,
              children: [
                _StatItem(
                  label: 'Registered',
                  value: stats.totalRegistered.toString(),
                  icon: Icons.people,
                ),
                _StatItem(
                  label: 'Windows',
                  value: stats.totalWindows.toString(),
                  icon: Icons.qr_code_scanner,
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _StatItem extends StatelessWidget {
  final String label;
  final String value;
  final IconData icon;
  
  const _StatItem({
    required this.label,
    required this.value,
    required this.icon,
  });
  
  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Icon(icon, size: 24, color: Theme.of(context).primaryColor),
        const SizedBox(height: 4),
        Text(
          value,
          style: Theme.of(context).textTheme.headlineSmall?.copyWith(
            fontWeight: FontWeight.bold,
          ),
        ),
        Text(
          label,
          style: Theme.of(context).textTheme.bodySmall,
        ),
      ],
    );
  }
}
```

### Completion Stats Card (Visual Breakdown)
```dart
class CompletionStatsCard extends StatelessWidget {
  final SessionAttendanceStats stats;
  
  const CompletionStatsCard({super.key, required this.stats});
  
  @override
  Widget build(BuildContext context) {
    final completion = stats.completionStats;
    final total = stats.totalRegistered;
    
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Completion Summary',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: 16),
            
            // Visual bar showing completion breakdown
            if (total > 0)
              ClipRRect(
                borderRadius: BorderRadius.circular(8),
                child: SizedBox(
                  height: 24,
                  child: Row(
                    children: [
                      if (completion.completedAll > 0)
                        Expanded(
                          flex: completion.completedAll,
                          child: Container(
                            color: Colors.green,
                            alignment: Alignment.center,
                            child: Text(
                              '${completion.completedAll}',
                              style: const TextStyle(
                                color: Colors.white,
                                fontWeight: FontWeight.bold,
                                fontSize: 12,
                              ),
                            ),
                          ),
                        ),
                      if (completion.completedPartial > 0)
                        Expanded(
                          flex: completion.completedPartial,
                          child: Container(
                            color: Colors.orange,
                            alignment: Alignment.center,
                            child: Text(
                              '${completion.completedPartial}',
                              style: const TextStyle(
                                color: Colors.white,
                                fontWeight: FontWeight.bold,
                                fontSize: 12,
                              ),
                            ),
                          ),
                        ),
                      if (completion.completedNone > 0)
                        Expanded(
                          flex: completion.completedNone,
                          child: Container(
                            color: Colors.red.shade300,
                            alignment: Alignment.center,
                            child: Text(
                              '${completion.completedNone}',
                              style: const TextStyle(
                                color: Colors.white,
                                fontWeight: FontWeight.bold,
                                fontSize: 12,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
            const SizedBox(height: 16),
            
            // Legend
            _LegendItem(
              color: Colors.green,
              label: 'Completed All Windows',
              count: completion.completedAll,
              percentage: total > 0 ? (completion.completedAll / total * 100) : 0,
            ),
            const SizedBox(height: 8),
            _LegendItem(
              color: Colors.orange,
              label: 'Partial Attendance',
              count: completion.completedPartial,
              percentage: total > 0 ? (completion.completedPartial / total * 100) : 0,
            ),
            const SizedBox(height: 8),
            _LegendItem(
              color: Colors.red.shade300,
              label: 'No Attendance',
              count: completion.completedNone,
              percentage: total > 0 ? (completion.completedNone / total * 100) : 0,
            ),
          ],
        ),
      ),
    );
  }
}

class _LegendItem extends StatelessWidget {
  final Color color;
  final String label;
  final int count;
  final double percentage;
  
  const _LegendItem({
    required this.color,
    required this.label,
    required this.count,
    required this.percentage,
  });
  
  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Container(
          width: 16,
          height: 16,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(4),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(child: Text(label)),
        Text(
          '$count (${percentage.toStringAsFixed(1)}%)',
          style: const TextStyle(fontWeight: FontWeight.bold),
        ),
      ],
    );
  }
}
```

### Window Summary Tile (Clickable to drill down)
```dart
class WindowSummaryTile extends StatelessWidget {
  final WindowSummary window;
  final int totalRegistered;
  final VoidCallback? onTap;
  
  const WindowSummaryTile({
    super.key,
    required this.window,
    required this.totalRegistered,
    this.onTap,
  });
  
  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ListTile(
        onTap: onTap,
        leading: CircleAvatar(
          backgroundColor: window.statusColor.withOpacity(0.2),
          child: Text(
            '${window.windowNumber}',
            style: TextStyle(
              color: window.statusColor,
              fontWeight: FontWeight.bold,
            ),
          ),
        ),
        title: Row(
          children: [
            Text('Window ${window.windowNumber}'),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
              decoration: BoxDecoration(
                color: window.statusColor.withOpacity(0.1),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: window.statusColor),
              ),
              child: Text(
                window.statusText,
                style: TextStyle(
                  fontSize: 12,
                  color: window.statusColor,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
          ],
        ),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const SizedBox(height: 4),
            Text(
              '${DateFormat.jm().format(window.opensAt)} - ${DateFormat.jm().format(window.closesAt)}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            const SizedBox(height: 4),
            LinearProgressIndicator(
              value: window.scanPercentage / 100,
              backgroundColor: Colors.grey.shade200,
              valueColor: AlwaysStoppedAnimation(window.statusColor),
            ),
            const SizedBox(height: 4),
            Text(
              '${window.totalScanned}/$totalRegistered scanned (${window.scanPercentage.toStringAsFixed(1)}%)',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ),
        trailing: const Icon(Icons.chevron_right),
      ),
    );
  }
}
```

---

## Navigation Flow

```
Activity Detail Page
       │
       ├── Sessions Tab
       │       │
       │       └── Session Card (tap)
       │               │
       │               ▼
       │       ┌──────────────────┐
       │       │ SESSION STATS    │  ◄── This page
       │       │ (Aggregate view) │
       │       └──────────────────┘
       │               │
       │               └── Window Tile (tap)
       │                       │
       │                       ▼
       │               ┌──────────────────┐
       │               │ WINDOW STATS     │
       │               │ (Student list)   │
       │               └──────────────────┘
```

---

## Key Differences from Window Stats

| Aspect | Window Stats | Session Stats |
|--------|--------------|---------------|
| **Purpose** | Detailed per-window view | Aggregate session overview |
| **Student List** | ✅ Includes all students | ❌ No student names |
| **Data Focus** | Who scanned this specific window | Overall completion rates |
| **Use Case** | Real-time monitoring | Session summary & reporting |
| **Navigation** | End destination | Drill-down to window stats |

---

## Testing Checklist

- [ ] Stats load correctly for sessions with 0, 1, and multiple windows
- [ ] Completion stats add up to `total_registered`
- [ ] Empty state handled (no registrations)
- [ ] Pull-to-refresh works
- [ ] Tapping window navigates to detailed window stats
- [ ] Error states display retry button
- [ ] Progress bar colors match percentage thresholds
- [ ] Date/time formatting respects device locale

---

## Related Endpoints

| Endpoint | Purpose |
|----------|---------|
| `GET /api/attendance/sessions/{session_id}/windows` | List windows in a session |
| `GET /api/attendance/activities/{id}/windows/{id}/stats` | Detailed window stats with student list |
| `GET /api/activities/{id}` | Activity details including sessions |
