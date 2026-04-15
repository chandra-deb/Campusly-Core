# Flutter Implementation Guide: Window Attendance Statistics

## 📋 Overview

This guide explains how to implement the **Window Attendance Statistics** feature in the Flutter mobile app. This feature allows **presidents** to view real-time attendance statistics for a specific QR attendance window.

**Use Case:** During or after an attendance window, the president can see:
- How many students are registered for the activity
- How many have scanned this specific window
- Which students scanned (with timestamps)
- Which students haven't scanned yet

---

## 🔗 API Endpoint

### Endpoint Details

```
GET /api/attendance/activities/{activity_id}/windows/{window_id}/stats
```

**Authentication:** Required (Bearer token)  
**Permission:** President of the organization that owns the activity  
**Response Format:** JSON

### Path Parameters

| Parameter | Type | Description |
|-----------|------|-------------|
| `activity_id` | `int` | The activity ID |
| `window_id` | `int` | The attendance window ID |

### Headers

```http
Authorization: Bearer {access_token}
Content-Type: application/json
```

---

## 📦 Response Schema

### Success Response (200 OK)

```json
{
  "window_id": 123,
  "window_number": 1,
  "opens_at": "2026-01-07T08:00:00Z",
  "closes_at": "2026-01-07T08:10:00Z",
  "is_active": false,
  "is_expired": true,
  "activity_id": 85,
  "activity_name": "Campus Cleanup Day",
  "session_number": 1,
  "total_registered": 150,
  "total_scanned": 147,
  "students": [
    {
      "student_id": 1,
      "student_number": "2024001",
      "name": "John Doe",
      "scanned": true,
      "scanned_at": "2026-01-07T08:05:23Z"
    },
    {
      "student_id": 2,
      "student_number": "2024002",
      "name": "Jane Smith",
      "scanned": false,
      "scanned_at": null
    }
  ]
}
```

### Error Responses

**404 Not Found** - Window doesn't exist or doesn't belong to the activity
```json
{
  "error": "Not Found",
  "message": "Window with id 123 not found"
}
```

**403 Forbidden** - User is not president of the organization
```json
{
  "error": "Forbidden",
  "message": "You must be the President of the organization to access this window."
}
```

**401 Unauthorized** - Invalid or missing token
```json
{
  "error": "Unauthorized",
  "message": "Invalid authentication credentials"
}
```

---

## 🎯 Dart Models

### Create New Models

Create a new file: `lib/models/window_attendance_stats.dart`

```dart
import 'package:freezed_annotation/freezed_annotation.dart';

part 'window_attendance_stats.freezed.dart';
part 'window_attendance_stats.g.dart';

/// Student scan status for a specific window
@freezed
class StudentScanStatus with _$StudentScanStatus {
  const factory StudentScanStatus({
    @JsonKey(name: 'student_id') required int studentId,
    @JsonKey(name: 'student_number') required String studentNumber,
    required String name,
    required bool scanned,
    @JsonKey(name: 'scanned_at') DateTime? scannedAt,
  }) = _StudentScanStatus;

  factory StudentScanStatus.fromJson(Map<String, dynamic> json) =>
      _$StudentScanStatusFromJson(json);
}

/// Window attendance statistics response
@freezed
class WindowAttendanceStats with _$WindowAttendanceStats {
  const factory WindowAttendanceStats({
    @JsonKey(name: 'window_id') required int windowId,
    @JsonKey(name: 'window_number') required int windowNumber,
    @JsonKey(name: 'opens_at') required DateTime opensAt,
    @JsonKey(name: 'closes_at') required DateTime closesAt,
    @JsonKey(name: 'is_active') required bool isActive,
    @JsonKey(name: 'is_expired') required bool isExpired,
    @JsonKey(name: 'activity_id') required int activityId,
    @JsonKey(name: 'activity_name') required String activityName,
    @JsonKey(name: 'session_number') required int sessionNumber,
    @JsonKey(name: 'total_registered') required int totalRegistered,
    @JsonKey(name: 'total_scanned') required int totalScanned,
    required List<StudentScanStatus> students,
  }) = _WindowAttendanceStats;

  factory WindowAttendanceStats.fromJson(Map<String, dynamic> json) =>
      _$WindowAttendanceStatsFromJson(json);
}

/// Extension for convenience methods
extension WindowAttendanceStatsX on WindowAttendanceStats {
  /// Get scan percentage (0-100)
  double get scanPercentage =>
      totalRegistered > 0 ? (totalScanned / totalRegistered * 100) : 0;

  /// Get list of students who scanned
  List<StudentScanStatus> get scannedStudents =>
      students.where((s) => s.scanned).toList();

  /// Get list of students who haven't scanned
  List<StudentScanStatus> get notScannedStudents =>
      students.where((s) => !s.scanned).toList();

  /// Get window status text
  String get statusText {
    if (isActive) return 'Active';
    if (isExpired) return 'Expired';
    return 'Upcoming';
  }

  /// Get window status color
  Color get statusColor {
    if (isActive) return Colors.green;
    if (isExpired) return Colors.grey;
    return Colors.orange;
  }
}
```

**Don't forget to run:**
```bash
flutter pub run build_runner build --delete-conflicting-outputs
```

---

## 🌐 API Service

### Update Attendance Service

Add to `lib/services/attendance_service.dart`:

```dart
import 'package:dio/dio.dart';
import '../models/window_attendance_stats.dart';

class AttendanceService {
  final Dio _dio;

  AttendanceService(this._dio);

  /// Get attendance statistics for a specific window
  /// 
  /// [activityId] - The activity ID
  /// [windowId] - The window ID
  /// 
  /// Throws [DioException] on network errors
  /// Throws [UnauthorizedException] if user is not president
  Future<WindowAttendanceStats> getWindowStats({
    required int activityId,
    required int windowId,
  }) async {
    try {
      final response = await _dio.get(
        '/attendance/activities/$activityId/windows/$windowId/stats',
      );

      return WindowAttendanceStats.fromJson(response.data);
    } on DioException catch (e) {
      if (e.response?.statusCode == 403) {
        throw UnauthorizedException(
          e.response?.data['message'] ?? 'Access denied',
        );
      }
      if (e.response?.statusCode == 404) {
        throw NotFoundException(
          e.response?.data['message'] ?? 'Window not found',
        );
      }
      rethrow;
    }
  }
}
```

---

## 🎨 UI Implementation

### State Management (Riverpod Example)

Create `lib/providers/window_stats_provider.dart`:

```dart
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../models/window_attendance_stats.dart';
import '../services/attendance_service.dart';

/// Provider for window attendance statistics
final windowStatsProvider = FutureProvider.autoDispose
    .family<WindowAttendanceStats, WindowStatsParams>((ref, params) async {
  final attendanceService = ref.watch(attendanceServiceProvider);
  
  return attendanceService.getWindowStats(
    activityId: params.activityId,
    windowId: params.windowId,
  );
});

/// Parameters for window stats
class WindowStatsParams {
  final int activityId;
  final int windowId;

  const WindowStatsParams({
    required this.activityId,
    required this.windowId,
  });

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is WindowStatsParams &&
          activityId == other.activityId &&
          windowId == other.windowId;

  @override
  int get hashCode => activityId.hashCode ^ windowId.hashCode;
}

/// Filtered students provider (for search/filter)
final filteredStudentsProvider = Provider.autoDispose
    .family<List<StudentScanStatus>, FilterParams>((ref, params) {
  final stats = ref.watch(windowStatsProvider(params.windowParams));
  
  return stats.when(
    data: (data) {
      var students = data.students;
      
      // Apply search filter
      if (params.searchQuery.isNotEmpty) {
        students = students.where((s) {
          final query = params.searchQuery.toLowerCase();
          return s.name.toLowerCase().contains(query) ||
              s.studentNumber.toLowerCase().contains(query);
        }).toList();
      }
      
      // Apply scan status filter
      switch (params.filterType) {
        case FilterType.scanned:
          students = students.where((s) => s.scanned).toList();
          break;
        case FilterType.notScanned:
          students = students.where((s) => !s.scanned).toList();
          break;
        case FilterType.all:
          break;
      }
      
      // Apply sorting
      switch (params.sortBy) {
        case SortBy.name:
          students.sort((a, b) => a.name.compareTo(b.name));
          break;
        case SortBy.studentNumber:
          students.sort((a, b) => a.studentNumber.compareTo(b.studentNumber));
          break;
        case SortBy.scanTime:
          students.sort((a, b) {
            if (a.scannedAt == null && b.scannedAt == null) return 0;
            if (a.scannedAt == null) return 1;
            if (b.scannedAt == null) return -1;
            return b.scannedAt!.compareTo(a.scannedAt!);
          });
          break;
      }
      
      return students;
    },
    loading: () => [],
    error: (_, __) => [],
  );
});

enum FilterType { all, scanned, notScanned }
enum SortBy { name, studentNumber, scanTime }

class FilterParams {
  final WindowStatsParams windowParams;
  final String searchQuery;
  final FilterType filterType;
  final SortBy sortBy;

  const FilterParams({
    required this.windowParams,
    this.searchQuery = '',
    this.filterType = FilterType.all,
    this.sortBy = SortBy.name,
  });
}
```

### Screen Implementation

Create `lib/screens/president/window_stats_screen.dart`:

```dart
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';
import '../../providers/window_stats_provider.dart';

class WindowStatsScreen extends ConsumerStatefulWidget {
  final int activityId;
  final int windowId;

  const WindowStatsScreen({
    Key? key,
    required this.activityId,
    required this.windowId,
  }) : super(key: key);

  @override
  ConsumerState<WindowStatsScreen> createState() => _WindowStatsScreenState();
}

class _WindowStatsScreenState extends ConsumerState<WindowStatsScreen> {
  String _searchQuery = '';
  FilterType _filterType = FilterType.all;
  SortBy _sortBy = SortBy.name;

  WindowStatsParams get _windowParams => WindowStatsParams(
        activityId: widget.activityId,
        windowId: widget.windowId,
      );

  @override
  Widget build(BuildContext context) {
    final statsAsync = ref.watch(windowStatsProvider(_windowParams));

    return Scaffold(
      appBar: AppBar(
        title: const Text('Attendance Statistics'),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh),
            onPressed: () {
              ref.invalidate(windowStatsProvider(_windowParams));
            },
          ),
        ],
      ),
      body: statsAsync.when(
        data: (stats) => _buildContent(stats),
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, stack) => _buildError(error),
      ),
    );
  }

  Widget _buildContent(WindowAttendanceStats stats) {
    final filteredStudents = ref.watch(
      filteredStudentsProvider(
        FilterParams(
          windowParams: _windowParams,
          searchQuery: _searchQuery,
          filterType: _filterType,
          sortBy: _sortBy,
        ),
      ),
    );

    return Column(
      children: [
        _buildHeader(stats),
        _buildFilters(),
        Expanded(
          child: _buildStudentList(filteredStudents),
        ),
      ],
    );
  }

  Widget _buildHeader(WindowAttendanceStats stats) {
    final dateFormat = DateFormat('MMM d, yyyy h:mm a');

    return Card(
      margin: const EdgeInsets.all(16),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Activity and session info
            Text(
              stats.activityName,
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 4),
            Text(
              'Session ${stats.sessionNumber} • Window ${stats.windowNumber}',
              style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                    color: Colors.grey[600],
                  ),
            ),
            const SizedBox(height: 16),

            // Window timing
            Row(
              children: [
                Icon(Icons.schedule, size: 16, color: Colors.grey[600]),
                const SizedBox(width: 4),
                Expanded(
                  child: Text(
                    '${dateFormat.format(stats.opensAt)} - ${dateFormat.format(stats.closesAt)}',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ),
                Chip(
                  label: Text(stats.statusText),
                  backgroundColor: stats.statusColor.withOpacity(0.2),
                  labelStyle: TextStyle(color: stats.statusColor),
                  materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
              ],
            ),
            const SizedBox(height: 16),

            // Statistics
            Row(
              children: [
                Expanded(
                  child: _buildStatCard(
                    'Total Registered',
                    stats.totalRegistered.toString(),
                    Icons.people,
                    Colors.blue,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _buildStatCard(
                    'Scanned',
                    stats.totalScanned.toString(),
                    Icons.check_circle,
                    Colors.green,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _buildStatCard(
                    'Scan Rate',
                    '${stats.scanPercentage.toStringAsFixed(1)}%',
                    Icons.analytics,
                    Colors.orange,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildStatCard(String label, String value, IconData icon, Color color) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withOpacity(0.1),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        children: [
          Icon(icon, color: color, size: 24),
          const SizedBox(height: 4),
          Text(
            value,
            style: TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
          Text(
            label,
            style: TextStyle(
              fontSize: 10,
              color: Colors.grey[600],
            ),
            textAlign: TextAlign.center,
          ),
        ],
      ),
    );
  }

  Widget _buildFilters() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16),
      child: Column(
        children: [
          // Search bar
          TextField(
            decoration: InputDecoration(
              hintText: 'Search by name or student number...',
              prefixIcon: const Icon(Icons.search),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(8),
              ),
              contentPadding: const EdgeInsets.symmetric(horizontal: 16),
            ),
            onChanged: (value) {
              setState(() {
                _searchQuery = value;
              });
            },
          ),
          const SizedBox(height: 8),

          // Filter chips
          Row(
            children: [
              // Status filter
              Expanded(
                child: SegmentedButton<FilterType>(
                  segments: const [
                    ButtonSegment(
                      value: FilterType.all,
                      label: Text('All'),
                    ),
                    ButtonSegment(
                      value: FilterType.scanned,
                      label: Text('Scanned'),
                    ),
                    ButtonSegment(
                      value: FilterType.notScanned,
                      label: Text('Not Scanned'),
                    ),
                  ],
                  selected: {_filterType},
                  onSelectionChanged: (Set<FilterType> newSelection) {
                    setState(() {
                      _filterType = newSelection.first;
                    });
                  },
                ),
              ),
              const SizedBox(width: 8),

              // Sort dropdown
              PopupMenuButton<SortBy>(
                icon: const Icon(Icons.sort),
                onSelected: (SortBy value) {
                  setState(() {
                    _sortBy = value;
                  });
                },
                itemBuilder: (context) => [
                  const PopupMenuItem(
                    value: SortBy.name,
                    child: Text('Sort by Name'),
                  ),
                  const PopupMenuItem(
                    value: SortBy.studentNumber,
                    child: Text('Sort by Student Number'),
                  ),
                  const PopupMenuItem(
                    value: SortBy.scanTime,
                    child: Text('Sort by Scan Time'),
                  ),
                ],
              ),
            ],
          ),
          const SizedBox(height: 8),
        ],
      ),
    );
  }

  Widget _buildStudentList(List<StudentScanStatus> students) {
    if (students.isEmpty) {
      return Center(
        child: Text(
          _searchQuery.isNotEmpty
              ? 'No students found'
              : 'No students registered',
          style: TextStyle(color: Colors.grey[600]),
        ),
      );
    }

    return ListView.separated(
      padding: const EdgeInsets.all(16),
      itemCount: students.length,
      separatorBuilder: (_, __) => const Divider(height: 1),
      itemBuilder: (context, index) {
        final student = students[index];
        return _buildStudentTile(student);
      },
    );
  }

  Widget _buildStudentTile(StudentScanStatus student) {
    final timeFormat = DateFormat('h:mm:ss a');

    return ListTile(
      leading: CircleAvatar(
        backgroundColor: student.scanned ? Colors.green : Colors.grey,
        child: Icon(
          student.scanned ? Icons.check : Icons.close,
          color: Colors.white,
        ),
      ),
      title: Text(student.name),
      subtitle: Text('Student #${student.studentNumber}'),
      trailing: student.scanned && student.scannedAt != null
          ? Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                const Text(
                  'Scanned',
                  style: TextStyle(
                    color: Colors.green,
                    fontWeight: FontWeight.bold,
                    fontSize: 12,
                  ),
                ),
                Text(
                  timeFormat.format(student.scannedAt!.toLocal()),
                  style: const TextStyle(fontSize: 11),
                ),
              ],
            )
          : const Chip(
              label: Text('Not scanned'),
              backgroundColor: Colors.grey,
              labelStyle: TextStyle(color: Colors.white, fontSize: 11),
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
            ),
    );
  }

  Widget _buildError(Object error) {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.error_outline, size: 48, color: Colors.grey[400]),
          const SizedBox(height: 16),
          Text(
            'Failed to load statistics',
            style: Theme.of(context).textTheme.titleMedium,
          ),
          const SizedBox(height: 8),
          Text(
            error.toString(),
            style: TextStyle(color: Colors.grey[600]),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: 16),
          ElevatedButton.icon(
            onPressed: () {
              ref.invalidate(windowStatsProvider(_windowParams));
            },
            icon: const Icon(Icons.refresh),
            label: const Text('Retry'),
          ),
        ],
      ),
    );
  }
}
```

---

## 🚀 Navigation

### From Window List Screen

```dart
// In your window list screen, add a button to view stats
IconButton(
  icon: const Icon(Icons.analytics),
  onPressed: () {
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (context) => WindowStatsScreen(
          activityId: activityId,
          windowId: window.id,
        ),
      ),
    );
  },
)
```

### Or use Named Routes

```dart
// routes.dart
static const String windowStats = '/president/window-stats';

// router
GoRoute(
  path: '/president/window-stats',
  name: 'windowStats',
  builder: (context, state) {
    final activityId = int.parse(state.queryParams['activityId']!);
    final windowId = int.parse(state.queryParams['windowId']!);
    
    return WindowStatsScreen(
      activityId: activityId,
      windowId: windowId,
    );
  },
),

// Usage
context.pushNamed(
  'windowStats',
  queryParams: {
    'activityId': activityId.toString(),
    'windowId': windowId.toString(),
  },
);
```

---

## ⚡ Performance Considerations

### 1. **Caching (Optional)**

If you want to reduce API calls, implement caching:

```dart
// Using riverpod with keepAlive
final windowStatsProvider = FutureProvider.family
    .autoDispose<WindowAttendanceStats, WindowStatsParams>((ref, params) async {
  // Keep alive for 5 minutes
  final link = ref.keepAlive();
  Timer(const Duration(minutes: 5), () {
    link.close();
  });
  
  final attendanceService = ref.watch(attendanceServiceProvider);
  return attendanceService.getWindowStats(
    activityId: params.activityId,
    windowId: params.windowId,
  );
});
```

### 2. **Pull to Refresh**

Add pull-to-refresh for real-time updates:

```dart
RefreshIndicator(
  onRefresh: () async {
    ref.invalidate(windowStatsProvider(_windowParams));
    // Wait for new data
    await ref.read(windowStatsProvider(_windowParams).future);
  },
  child: _buildStudentList(filteredStudents),
)
```

### 3. **Auto-refresh for Active Windows**

For active windows, refresh automatically:

```dart
@override
void initState() {
  super.initState();
  
  // Auto-refresh every 30 seconds if window is active
  _timer = Timer.periodic(const Duration(seconds: 30), (_) {
    final stats = ref.read(windowStatsProvider(_windowParams)).value;
    if (stats?.isActive == true) {
      ref.invalidate(windowStatsProvider(_windowParams));
    }
  });
}

@override
void dispose() {
  _timer?.cancel();
  super.dispose();
}
```

---

## 🧪 Testing

### Unit Test Example

```dart
void main() {
  group('WindowAttendanceStats', () {
    test('calculates scan percentage correctly', () {
      final stats = WindowAttendanceStats(
        windowId: 1,
        windowNumber: 1,
        opensAt: DateTime.now(),
        closesAt: DateTime.now(),
        isActive: false,
        isExpired: true,
        activityId: 1,
        activityName: 'Test',
        sessionNumber: 1,
        totalRegistered: 100,
        totalScanned: 75,
        students: [],
      );

      expect(stats.scanPercentage, 75.0);
    });

    test('filters scanned students correctly', () {
      final stats = WindowAttendanceStats(
        // ... other fields
        students: [
          StudentScanStatus(
            studentId: 1,
            studentNumber: '001',
            name: 'John',
            scanned: true,
            scannedAt: DateTime.now(),
          ),
          StudentScanStatus(
            studentId: 2,
            studentNumber: '002',
            name: 'Jane',
            scanned: false,
            scannedAt: null,
          ),
        ],
      );

      expect(stats.scannedStudents.length, 1);
      expect(stats.notScannedStudents.length, 1);
    });
  });
}
```

---

## 📱 UI/UX Recommendations

### 1. **Visual Indicators**
- ✅ Green checkmark for scanned students
- ⏳ Grey/orange indicator for not scanned
- 🟢 Active window badge
- 🔴 Expired window badge

### 2. **Real-time Feel**
- Pull-to-refresh gesture
- Auto-refresh for active windows
- Loading skeleton during refresh
- Optimistic UI updates

### 3. **Export Feature (Optional)**
Add ability to export to CSV/Excel:

```dart
IconButton(
  icon: const Icon(Icons.download),
  onPressed: () => _exportToCSV(stats),
)

Future<void> _exportToCSV(WindowAttendanceStats stats) async {
  // Generate CSV
  final csv = const ListToCsvConverter().convert([
    ['Student Number', 'Name', 'Scanned', 'Scan Time'],
    ...stats.students.map((s) => [
      s.studentNumber,
      s.name,
      s.scanned ? 'Yes' : 'No',
      s.scannedAt?.toIso8601String() ?? 'N/A',
    ]),
  ]);
  
  // Save to file
  final directory = await getApplicationDocumentsDirectory();
  final file = File('${directory.path}/attendance_${stats.windowId}.csv');
  await file.writeAsString(csv);
  
  // Share file
  await Share.shareXFiles([XFile(file.path)]);
}
```

---

## 🐛 Error Handling

### Handle Common Errors

```dart
Widget _buildError(Object error) {
  String message = 'Something went wrong';
  IconData icon = Icons.error_outline;
  
  if (error is UnauthorizedException) {
    message = 'You do not have permission to view this data';
    icon = Icons.lock;
  } else if (error is NotFoundException) {
    message = 'Window not found or has been deleted';
    icon = Icons.search_off;
  } else if (error is DioException) {
    if (error.type == DioExceptionType.connectionTimeout ||
        error.type == DioExceptionType.receiveTimeout) {
      message = 'Connection timeout. Please check your internet.';
      icon = Icons.wifi_off;
    } else if (error.type == DioExceptionType.connectionError) {
      message = 'No internet connection';
      icon = Icons.wifi_off;
    }
  }
  
  return Center(
    child: Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Icon(icon, size: 64, color: Colors.grey[400]),
        const SizedBox(height: 16),
        Text(message, textAlign: TextAlign.center),
        const SizedBox(height: 16),
        ElevatedButton(
          onPressed: () => ref.invalidate(windowStatsProvider(_windowParams)),
          child: const Text('Retry'),
        ),
      ],
    ),
  );
}
```

---

## ✅ Checklist

Before marking this feature as complete, ensure:

- [ ] Models created with proper JSON serialization
- [ ] API service method implemented with error handling
- [ ] Provider/state management configured
- [ ] UI screen created with all components
- [ ] Search functionality works
- [ ] Filter by scan status works
- [ ] Sorting works (name, student number, scan time)
- [ ] Pull-to-refresh implemented
- [ ] Error states handled gracefully
- [ ] Loading states displayed
- [ ] Empty states handled
- [ ] Navigation from window list works
- [ ] Permission errors handled
- [ ] Unit tests written
- [ ] Widget tests written (optional)
- [ ] Tested on Android and iOS
- [ ] Tested with different screen sizes
- [ ] Tested with slow internet
- [ ] Tested offline behavior

---

## 📞 Support

If you encounter any issues:

1. Check the API response format matches the models
2. Verify authentication token is being sent
3. Check user has president role for the organization
4. Ensure `activity_id` and `window_id` are correct
5. Check console logs for detailed error messages

**Backend API Documentation:** `/docs` (Swagger UI)  
**Backend Developer:** Contact for any API-related issues
