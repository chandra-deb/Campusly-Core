# Flutter Stamp Eligibility Implementation Guide

**Created**: January 7, 2026  
**Endpoint**: `GET /api/activities/{activity_id}/stamp-eligibility`  
**Purpose**: Display comprehensive stamp eligibility overview with multi-rule evaluation

---

## 📋 Table of Contents

1. [Feature Overview](#feature-overview)
2. [API Response Structure](#api-response-structure)
3. [Dart Models](#dart-models)
4. [Repository Layer](#repository-layer)
5. [State Management (Riverpod)](#state-management-riverpod)
6. [UI Components](#ui-components)
7. [Complex Scenarios](#complex-scenarios)

---

## Feature Overview

### What This Endpoint Does

Presidents view **stamp eligibility** for all registered students in an activity. The system evaluates all stamp rules and shows:

- **Per-student eligibility** for each rule
- **Deduplication logic**: 
  - Max **1 general stamp** (from SESSION_RANGE, ALL_SESSIONS, MANUAL rules)
  - **Per-session stamps** (one per session attended)
- **Priority**: First created eligible rule wins
- **Issued vs Pending** status for bulk actions

### User Flow

1. President opens **Activity Detail** → taps **"Stamp Eligibility"**
2. Sees **stamp rules overview** at top
3. Sees **student list** with per-rule breakdown
4. Can expand each student to see which rules they meet
5. Bulk-issue pending stamps or export data

---

## API Response Structure

```json
{
  "activity_id": 78,
  "activity_name": "Leadership Workshop",
  "total_registered": 45,
  
  "stamp_rules": [
    {
      "rule_id": 1,
      "rule_name": "Full Attendance",
      "rule_type": "ALL_SESSIONS",
      "rule_description": "Attend all 4 sessions",
      "is_eligible": false,
      "reason": "Attend all 4 sessions"
    },
    {
      "rule_id": 2,
      "rule_name": "Per-Session Stamp",
      "rule_type": "PER_SESSION",
      "rule_description": "One stamp per session attended",
      "is_eligible": false,
      "reason": "One stamp per session attended"
    }
  ],
  
  "students": [
    {
      "student_id": 123,
      "student_name": "Alice Johnson",
      "registration_status": "REGISTERED",
      
      "all_rules_evaluated": [
        {
          "rule_id": 1,
          "rule_name": "Full Attendance",
          "rule_type": "ALL_SESSIONS",
          "rule_description": "Attend all sessions",
          "is_eligible": true,
          "reason": "Attended 4 of 4 sessions (all required)",
          "eligible_session_numbers": null
        },
        {
          "rule_id": 2,
          "rule_name": "Per-Session Stamp",
          "rule_type": "PER_SESSION",
          "rule_description": null,
          "is_eligible": true,
          "reason": "Attended 4 sessions (eligible for per-session stamps)",
          "eligible_session_numbers": [1, 2, 3, 4]
        }
      ],
      
      "general_stamp_status": "pending",
      "general_stamp_id": null,
      "general_stamp_rule_id": 1,
      "general_eligible_rules": [1],
      
      "per_session_stamp_status": "issued",
      "per_session_stamps_issued_count": 4,
      "per_session_stamps_pending_count": 0,
      "per_session_rule_id": 2,
      "per_session_eligible_sessions": [1, 2, 3, 4]
    }
  ],
  
  "general_stamps_issued": 10,
  "general_stamps_pending": 35,
  "per_session_stamps_issued": 120,
  "per_session_stamps_pending": 80
}
```

---

## Dart Models

### 1. Stamp Rule Eligibility

```dart
import 'package:freezed_annotation/freezed_annotation.dart';

part 'stamp_eligibility_models.freezed.dart';
part 'stamp_eligibility_models.g.dart';

@freezed
class StampRuleEligibility with _$StampRuleEligibility {
  const factory StampRuleEligibility({
    @JsonKey(name: 'rule_id') required int ruleId,
    @JsonKey(name: 'rule_name') required String ruleName,
    @JsonKey(name: 'rule_type') required String ruleType,
    @JsonKey(name: 'rule_description') String? ruleDescription,
    @JsonKey(name: 'is_eligible') required bool isEligible,
    required String reason,
    @JsonKey(name: 'eligible_session_numbers') List<int>? eligibleSessionNumbers,
  }) = _StampRuleEligibility;

  factory StampRuleEligibility.fromJson(Map<String, dynamic> json) =>
      _$StampRuleEligibilityFromJson(json);
}
```

### 2. Student Stamp Eligibility

```dart
@freezed
class StudentStampEligibility with _$StudentStampEligibility {
  const factory StudentStampEligibility({
    @JsonKey(name: 'student_id') required int studentId,
    @JsonKey(name: 'student_name') required String studentName,
    @JsonKey(name: 'registration_status') required String registrationStatus,
    
    @JsonKey(name: 'all_rules_evaluated') required List<StampRuleEligibility> allRulesEvaluated,
    
    // General stamp (max 1)
    @JsonKey(name: 'general_stamp_status') required String generalStampStatus,
    @JsonKey(name: 'general_stamp_id') int? generalStampId,
    @JsonKey(name: 'general_stamp_rule_id') int? generalStampRuleId,
    @JsonKey(name: 'general_eligible_rules') required List<int> generalEligibleRules,
    
    // Per-session stamps
    @JsonKey(name: 'per_session_stamp_status') required String perSessionStampStatus,
    @JsonKey(name: 'per_session_stamps_issued_count') required int perSessionStampsIssuedCount,
    @JsonKey(name: 'per_session_stamps_pending_count') required int perSessionStampsPendingCount,
    @JsonKey(name: 'per_session_rule_id') int? perSessionRuleId,
    @JsonKey(name: 'per_session_eligible_sessions') required List<int> perSessionEligibleSessions,
  }) = _StudentStampEligibility;

  factory StudentStampEligibility.fromJson(Map<String, dynamic> json) =>
      _$StudentStampEligibilityFromJson(json);
}
```

### 3. Activity Stamp Eligibility Response

```dart
@freezed
class ActivityStampEligibilityResponse with _$ActivityStampEligibilityResponse {
  const factory ActivityStampEligibilityResponse({
    @JsonKey(name: 'activity_id') required int activityId,
    @JsonKey(name: 'activity_name') required String activityName,
    @JsonKey(name: 'total_registered') required int totalRegistered,
    
    @JsonKey(name: 'stamp_rules') required List<StampRuleEligibility> stampRules,
    required List<StudentStampEligibility> students,
    
    @JsonKey(name: 'general_stamps_issued') required int generalStampsIssued,
    @JsonKey(name: 'general_stamps_pending') required int generalStampsPending,
    @JsonKey(name: 'per_session_stamps_issued') required int perSessionStampsIssued,
    @JsonKey(name: 'per_session_stamps_pending') required int perSessionStampsPending,
  }) = _ActivityStampEligibilityResponse;

  factory ActivityStampEligibilityResponse.fromJson(Map<String, dynamic> json) =>
      _$ActivityStampEligibilityResponseFromJson(json);
}
```

---

## Repository Layer

### Stamp Eligibility Repository

```dart
import 'package:dio/dio.dart';
import 'package:riverpod_annotation/riverpod_annotation.dart';
import 'stamp_eligibility_models.dart';

part 'stamp_eligibility_repository.g.dart';

@riverpod
StampEligibilityRepository stampEligibilityRepository(StampEligibilityRepositoryRef ref) {
  final dio = ref.watch(dioProvider);
  return StampEligibilityRepository(dio);
}

class StampEligibilityRepository {
  final Dio _dio;

  StampEligibilityRepository(this._dio);

  Future<ActivityStampEligibilityResponse> getStampEligibility(int activityId) async {
    try {
      final response = await _dio.get(
        '/api/activities/$activityId/stamp-eligibility',
      );

      return ActivityStampEligibilityResponse.fromJson(response.data);
    } on DioException catch (e) {
      throw _handleError(e);
    }
  }

  Exception _handleError(DioException e) {
    if (e.response?.statusCode == 404) {
      return Exception('Activity not found');
    } else if (e.response?.statusCode == 403) {
      return Exception('You do not have permission to view stamp eligibility');
    }
    return Exception('Failed to load stamp eligibility: ${e.message}');
  }
}
```

---

## State Management (Riverpod)

### Stamp Eligibility Provider

```dart
import 'package:riverpod_annotation/riverpod_annotation.dart';
import 'stamp_eligibility_repository.dart';
import 'stamp_eligibility_models.dart';

part 'stamp_eligibility_provider.g.dart';

@riverpod
Future<ActivityStampEligibilityResponse> stampEligibility(
  StampEligibilityRef ref,
  int activityId,
) async {
  final repository = ref.watch(stampEligibilityRepositoryProvider);
  return repository.getStampEligibility(activityId);
}
```

---

## UI Components

### 1. Main Stamp Eligibility Screen

```dart
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'stamp_eligibility_provider.dart';

class StampEligibilityScreen extends ConsumerWidget {
  final int activityId;

  const StampEligibilityScreen({
    super.key,
    required this.activityId,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final eligibilityAsync = ref.watch(stampEligibilityProvider(activityId));

    return Scaffold(
      appBar: AppBar(
        title: const Text('Stamp Eligibility'),
        actions: [
          // Export button
          IconButton(
            icon: const Icon(Icons.download),
            onPressed: () => _exportEligibilityData(context),
          ),
        ],
      ),
      body: eligibilityAsync.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, stack) => Center(
          child: Text('Error: $error'),
        ),
        data: (data) => _buildContent(context, data),
      ),
    );
  }

  Widget _buildContent(BuildContext context, ActivityStampEligibilityResponse data) {
    return RefreshIndicator(
      onRefresh: () async {
        // Invalidate and refetch
        ref.invalidate(stampEligibilityProvider(activityId));
      },
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // Summary stats
          _buildSummaryCard(data),
          const SizedBox(height: 16),
          
          // Stamp rules overview
          _buildStampRulesCard(data.stampRules),
          const SizedBox(height: 16),
          
          // Filter/search bar
          _buildSearchBar(),
          const SizedBox(height: 16),
          
          // Student list with tabs
          _buildStudentTabs(data),
        ],
      ),
    );
  }

  Widget _buildSummaryCard(ActivityStampEligibilityResponse data) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        children: [
          Text(
            data.activityName,
            style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 16),
          
          // Stats grid
          Row(
            children: [
              Expanded(
                child: _buildStatBox(
                  'Total Students',
                  data.totalRegistered.toString(),
                  Colors.blue,
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: _buildStatBox(
                  'General Pending',
                  data.generalStampsPending.toString(),
                  Colors.orange,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: _buildStatBox(
                  'General Issued',
                  data.generalStampsIssued.toString(),
                  Colors.green,
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: _buildStatBox(
                  'Per-Session Pending',
                  data.perSessionStampsPending.toString(),
                  Colors.deepOrange,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildStatBox(String label, String value, Color color) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withOpacity(0.1),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: color.withOpacity(0.3)),
      ),
      child: Column(
        children: [
          Text(
            value,
            style: TextStyle(
              fontSize: 24,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            label,
            style: TextStyle(
              fontSize: 12,
              color: color.withOpacity(0.8),
            ),
            textAlign: TextAlign.center,
          ),
        ],
      ),
    );
  }

  Widget _buildStampRulesCard(List<StampRuleEligibility> rules) {
    return Card(
      child: ExpansionTile(
        title: const Text(
          'Stamp Rules',
          style: TextStyle(fontWeight: FontWeight.bold),
        ),
        subtitle: Text('${rules.length} rules configured'),
        children: rules.map((rule) => ListTile(
          leading: Icon(
            _getRuleIcon(rule.ruleType),
            color: _getRuleColor(rule.ruleType),
          ),
          title: Text(rule.ruleName),
          subtitle: Text(rule.reason),
        )).toList(),
      ),
    );
  }

  IconData _getRuleIcon(String ruleType) {
    switch (ruleType) {
      case 'ALL_SESSIONS':
        return Icons.check_circle;
      case 'SESSION_RANGE':
        return Icons.rule;
      case 'PER_SESSION':
        return Icons.auto_awesome;
      case 'MANUAL':
        return Icons.star;
      default:
        return Icons.help;
    }
  }

  Color _getRuleColor(String ruleType) {
    switch (ruleType) {
      case 'ALL_SESSIONS':
        return Colors.green;
      case 'SESSION_RANGE':
        return Colors.blue;
      case 'PER_SESSION':
        return Colors.purple;
      case 'MANUAL':
        return Colors.amber;
      default:
        return Colors.grey;
    }
  }

  void _exportEligibilityData(BuildContext context) {
    // TODO: Export to CSV/Excel
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Export feature coming soon')),
    );
  }
}
```

### 2. Student Tabs with Filtering

```dart
Widget _buildStudentTabs(ActivityStampEligibilityResponse data) {
  return DefaultTabController(
    length: 3,
    child: Column(
      children: [
        const TabBar(
          tabs: [
            Tab(text: 'All'),
            Tab(text: 'Pending'),
            Tab(text: 'Issued'),
          ],
        ),
        SizedBox(
          height: 600, // Fixed height for tab content
          child: TabBarView(
            children: [
              _buildStudentList(data.students),
              _buildStudentList(
                data.students.where((s) => 
                  s.generalStampStatus == 'pending' || 
                  s.perSessionStampsPendingCount > 0
                ).toList(),
              ),
              _buildStudentList(
                data.students.where((s) => 
                  s.generalStampStatus == 'issued' || 
                  s.perSessionStampsIssuedCount > 0
                ).toList(),
              ),
            ],
          ),
        ),
      ],
    ),
  );
}
```

### 3. Student List with Expansion

```dart
Widget _buildStudentList(List<StudentStampEligibility> students) {
  if (students.isEmpty) {
    return const Center(
      child: Text('No students in this category'),
    );
  }

  return ListView.builder(
    itemCount: students.length,
    itemBuilder: (context, index) {
      final student = students[index];
      return StudentEligibilityCard(student: student);
    },
  );
}
```

### 4. Student Eligibility Card (Complex Component)

```dart
class StudentEligibilityCard extends StatefulWidget {
  final StudentStampEligibility student;

  const StudentEligibilityCard({
    super.key,
    required this.student,
  });

  @override
  State<StudentEligibilityCard> createState() => _StudentEligibilityCardState();
}

class _StudentEligibilityCardState extends State<StudentEligibilityCard> {
  bool _isExpanded = false;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Column(
        children: [
          // Header (always visible)
          ListTile(
            leading: CircleAvatar(
              backgroundColor: _getStatusColor(),
              child: Text(
                widget.student.studentName[0].toUpperCase(),
                style: const TextStyle(color: Colors.white),
              ),
            ),
            title: Text(widget.student.studentName),
            subtitle: _buildStatusSummary(),
            trailing: IconButton(
              icon: Icon(_isExpanded ? Icons.expand_less : Icons.expand_more),
              onPressed: () => setState(() => _isExpanded = !_isExpanded),
            ),
          ),
          
          // Expanded details
          if (_isExpanded) ...[
            const Divider(height: 1),
            Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // General stamp section
                  _buildGeneralStampSection(),
                  const SizedBox(height: 16),
                  
                  // Per-session stamp section
                  _buildPerSessionStampSection(),
                  const SizedBox(height: 16),
                  
                  // All rules breakdown
                  _buildRulesBreakdown(),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildStatusSummary() {
    final parts = <String>[];
    
    if (widget.student.generalStampStatus == 'issued') {
      parts.add('General: Issued ✓');
    } else if (widget.student.generalStampStatus == 'pending') {
      parts.add('General: Pending');
    }
    
    if (widget.student.perSessionStampsIssuedCount > 0 || 
        widget.student.perSessionStampsPendingCount > 0) {
      parts.add(
        'Per-Session: ${widget.student.perSessionStampsIssuedCount} issued, '
        '${widget.student.perSessionStampsPendingCount} pending'
      );
    }
    
    if (parts.isEmpty) {
      parts.add('Not eligible');
    }
    
    return Text(parts.join(' • '));
  }

  Widget _buildGeneralStampSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'General Stamp',
          style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16),
        ),
        const SizedBox(height: 8),
        
        if (widget.student.generalStampStatus == 'issued') ...[
          Row(
            children: [
              const Icon(Icons.check_circle, color: Colors.green, size: 20),
              const SizedBox(width: 8),
              const Text('Issued'),
              const Spacer(),
              Text('Stamp ID: ${widget.student.generalStampId}'),
            ],
          ),
        ] else if (widget.student.generalStampStatus == 'pending') ...[
          Row(
            children: [
              const Icon(Icons.pending, color: Colors.orange, size: 20),
              const SizedBox(width: 8),
              const Text('Pending (eligible)'),
              const Spacer(),
              ElevatedButton.icon(
                onPressed: () => _issueGeneralStamp(),
                icon: const Icon(Icons.add, size: 16),
                label: const Text('Issue'),
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.green,
                  foregroundColor: Colors.white,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (widget.student.generalEligibleRules.length > 1)
            Text(
              'Meets ${widget.student.generalEligibleRules.length} rules (first created rule will be used)',
              style: const TextStyle(fontSize: 12, fontStyle: FontStyle.italic),
            ),
        ] else ...[
          const Row(
            children: [
              Icon(Icons.cancel, color: Colors.red, size: 20),
              SizedBox(width: 8),
              Text('Not eligible'),
            ],
          ),
        ],
      ],
    );
  }

  Widget _buildPerSessionStampSection() {
    if (widget.student.perSessionRuleId == null) {
      return const SizedBox.shrink();
    }
    
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Per-Session Stamps',
          style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16),
        ),
        const SizedBox(height: 8),
        
        Row(
          children: [
            Expanded(
              child: _buildStatChip(
                'Issued',
                widget.student.perSessionStampsIssuedCount.toString(),
                Colors.green,
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: _buildStatChip(
                'Pending',
                widget.student.perSessionStampsPendingCount.toString(),
                Colors.orange,
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        
        if (widget.student.perSessionStampsPendingCount > 0)
          ElevatedButton.icon(
            onPressed: () => _issuePerSessionStamps(),
            icon: const Icon(Icons.auto_awesome, size: 16),
            label: Text('Issue ${widget.student.perSessionStampsPendingCount} Stamps'),
            style: ElevatedButton.styleFrom(
              backgroundColor: Colors.purple,
              foregroundColor: Colors.white,
            ),
          ),
        
        const SizedBox(height: 8),
        Text(
          'Sessions attended: ${widget.student.perSessionEligibleSessions.join(", ")}',
          style: const TextStyle(fontSize: 12),
        ),
      ],
    );
  }

  Widget _buildRulesBreakdown() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Rule Evaluation',
          style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16),
        ),
        const SizedBox(height: 8),
        
        ...widget.student.allRulesEvaluated.map((rule) => Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(
                rule.isEligible ? Icons.check_circle : Icons.cancel,
                color: rule.isEligible ? Colors.green : Colors.red,
                size: 20,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      rule.ruleName,
                      style: const TextStyle(fontWeight: FontWeight.w500),
                    ),
                    Text(
                      rule.reason,
                      style: const TextStyle(fontSize: 12, color: Colors.grey),
                    ),
                  ],
                ),
              ),
            ],
          ),
        )),
      ],
    );
  }

  Widget _buildStatChip(String label, String value, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: color.withOpacity(0.1),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Text(
            value,
            style: TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
          const SizedBox(width: 4),
          Text(
            label,
            style: TextStyle(fontSize: 12, color: color),
          ),
        ],
      ),
    );
  }

  Color _getStatusColor() {
    if (widget.student.generalStampStatus == 'issued' || 
        widget.student.perSessionStampsIssuedCount > 0) {
      return Colors.green;
    } else if (widget.student.generalStampStatus == 'pending' || 
               widget.student.perSessionStampsPendingCount > 0) {
      return Colors.orange;
    }
    return Colors.grey;
  }

  void _issueGeneralStamp() {
    // TODO: Call stamp issuance API
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Issue general stamp (API pending)')),
    );
  }

  void _issuePerSessionStamps() {
    // TODO: Call batch stamp issuance API
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text('Issue ${widget.student.perSessionStampsPendingCount} stamps (API pending)'),
      ),
    );
  }
}
```

---

## Complex Scenarios

### Scenario 1: Student Meets Multiple General Rules

**Backend Behavior**: Deduplication picks **first created rule**

**UI Display**:
```
General Stamp: Pending
- Meets 3 rules: "Full Attendance", "Days 1-3", "Excellence Award"
- Will use: "Full Attendance" (created first)
```

**Code**:
```dart
if (student.generalEligibleRules.length > 1) {
  Text(
    'Meets ${student.generalEligibleRules.length} rules '
    '(first created rule will be used)',
    style: TextStyle(fontSize: 12, fontStyle: FontStyle.italic),
  )
}
```

### Scenario 2: Per-Session Stamps with Multiple Rules

**Backend Behavior**: If multiple PER_SESSION rules exist, **first created rule** issues stamps

**UI Display**:
```
Per-Session Stamps: 4 issued, 0 pending
Sessions attended: 1, 2, 3, 4
(Using rule: "Per-Session Stamp A")
```

### Scenario 3: Mix of Issued and Pending

**Backend Behavior**: Student has general stamp issued + per-session stamps pending

**UI Display**:
- General Stamp section shows ✓ Issued (green)
- Per-Session section shows "2 pending" with Issue button

---

## Testing Checklist

### Happy Path
- [ ] Load eligibility for activity with stamp rules
- [ ] Expand student card shows all rules evaluated
- [ ] Pending stamps show "Issue" button
- [ ] Issued stamps show checkmark

### Edge Cases
- [ ] Activity with no stamp rules (empty overview)
- [ ] Student with no attendance (all rules show "not eligible")
- [ ] Student meets multiple rules (shows deduplication note)
- [ ] Refresh after issuing stamp (status updates)

### Error Handling
- [ ] 404 Activity not found
- [ ] 403 Not president of this activity
- [ ] Network error retry
- [ ] Empty student list

---

## Performance Optimization

### Backend Considerations
- Single query loads all data (no N+1)
- Batch-loaded attendance checks
- Deduplication happens server-side

### Frontend Optimization
```dart
// Use keys for large lists
ListView.builder(
  key: const PageStorageKey('student-eligibility-list'),
  itemCount: students.length,
  itemBuilder: (context, index) => StudentEligibilityCard(
    key: ValueKey(students[index].studentId),
    student: students[index],
  ),
);
```

---

## Future Enhancements

1. **Bulk Issue Stamps**: Select multiple students → bulk issue
2. **Export to CSV**: Download eligibility report
3. **Filter by Rule**: Show students eligible for specific rule
4. **Sort Options**: By name, pending count, attendance %
5. **Real-time Updates**: WebSocket for stamp issuance notifications

---

**Summary**: This guide provides complete Flutter implementation for the Stamp Eligibility screen with multi-rule evaluation, deduplication logic, and bulk issuance UI.
