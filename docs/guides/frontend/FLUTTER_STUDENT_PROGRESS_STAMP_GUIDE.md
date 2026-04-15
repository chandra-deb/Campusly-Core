# Flutter Student Progress with Stamp Status Guide

**Created**: January 8, 2025  
**Endpoint**: `GET /api/attendance/activities/{activity_id}/progress`  
**Purpose**: Show students their attendance progress AND stamp eligibility status

---

## 📋 Table of Contents

1. [Feature Overview](#feature-overview)
2. [API Response Structure](#api-response-structure)
3. [Dart Models](#dart-models)
4. [UI Components](#ui-components)
5. [Progress Message Examples](#progress-message-examples)
6. [Migration Checklist](#migration-checklist)

---

## Feature Overview

### What This Enhancement Does

The existing student progress endpoint now includes **stamp eligibility status**. Students can see:

- Which stamps they've **already earned**
- Which stamps they're **eligible to earn** (pending)
- Their **progress toward each stamp rule**
- **What they need to do** to become eligible

### Key Differences from President View

| Aspect | Student View (This Guide) | President View |
|--------|---------------------------|----------------|
| Endpoint | `GET /activities/{id}/progress` | `GET /activities/{id}/stamp-eligibility` |
| Focus | Self-progress only | All students |
| Data | Personal stamp status | Bulk eligibility data |
| Actions | View only | Issue stamps |

---

## API Response Structure

### Enhanced Response (with stamp_status)

```json
{
  "activity_id": 1,
  "activity_title": "Workshop Series",
  "total_sessions": 4,
  "completed_sessions": 2,
  "total_windows": 8,
  "attended_windows": 4,
  "sessions": [
    {
      "session_id": 1,
      "session_number": 1,
      "session_title": "Day 1",
      "total_windows": 2,
      "attended_windows": 2,
      "is_complete": true
    },
    {
      "session_id": 2,
      "session_number": 2,
      "session_title": "Day 2",
      "total_windows": 2,
      "attended_windows": 2,
      "is_complete": true
    }
  ],
  "stamp_status": {
    "has_rules": true,
    "total_stamps_earned": 1,
    "total_stamps_pending": 2,
    "general_stamp_eligible": false,
    "general_stamp_issued": false,
    "general_stamp_id": null,
    "general_stamp_rule_name": "Perfect Attendance",
    "general_stamp_earned_on": null,
    "per_session_stamps_eligible": 2,
    "per_session_stamps_issued": 1,
    "per_session_stamps_pending": 1,
    "rules": [
      {
        "rule_id": 1,
        "rule_name": "Perfect Attendance",
        "rule_type": "ALL_SESSIONS",
        "is_eligible": false,
        "is_issued": false,
        "stamp_id": null,
        "earned_on": null,
        "reason": "Not eligible: 2/4 sessions completed",
        "progress_message": "Attended 2/4 sessions. Need 2 more"
      },
      {
        "rule_id": 2,
        "rule_name": "Session Participation",
        "rule_type": "PER_SESSION",
        "is_eligible": true,
        "is_issued": false,
        "stamp_id": null,
        "earned_on": null,
        "reason": "Eligible for 2 session stamps",
        "progress_message": "✅ Eligible for 2 session stamp(s)",
        "eligible_session_numbers": [1, 2],
        "per_session_stamps_issued": 1,
        "per_session_stamps_pending": 1
      }
    ]
  }
}
```

### When stamp_status is null

If the activity has no stamp rules configured, `stamp_status` will be `null`:

```json
{
  "activity_id": 1,
  "total_sessions": 4,
  "completed_sessions": 2,
  ...
  "stamp_status": null
}
```

---

## Dart Models

### StudentRuleStatus

```dart
/// Represents a student's status for a single stamp rule
class StudentRuleStatus {
  final int ruleId;
  final String ruleName;
  final String ruleType;  // ALL_SESSIONS, SESSION_RANGE, PER_SESSION, MANUAL
  final bool isEligible;
  final bool isIssued;
  final int? stampId;
  final DateTime? earnedOn;
  final String reason;
  final String progressMessage;
  
  // For PER_SESSION rules only
  final List<int>? eligibleSessionNumbers;
  final int? perSessionStampsIssued;
  final int? perSessionStampsPending;
  
  StudentRuleStatus({
    required this.ruleId,
    required this.ruleName,
    required this.ruleType,
    required this.isEligible,
    required this.isIssued,
    this.stampId,
    this.earnedOn,
    required this.reason,
    required this.progressMessage,
    this.eligibleSessionNumbers,
    this.perSessionStampsIssued,
    this.perSessionStampsPending,
  });
  
  factory StudentRuleStatus.fromJson(Map<String, dynamic> json) {
    return StudentRuleStatus(
      ruleId: json['rule_id'],
      ruleName: json['rule_name'],
      ruleType: json['rule_type'],
      isEligible: json['is_eligible'],
      isIssued: json['is_issued'],
      stampId: json['stamp_id'],
      earnedOn: json['earned_on'] != null 
          ? DateTime.parse(json['earned_on']) 
          : null,
      reason: json['reason'],
      progressMessage: json['progress_message'],
      eligibleSessionNumbers: json['eligible_session_numbers'] != null
          ? List<int>.from(json['eligible_session_numbers'])
          : null,
      perSessionStampsIssued: json['per_session_stamps_issued'],
      perSessionStampsPending: json['per_session_stamps_pending'],
    );
  }
  
  /// Whether stamp is eligible but not yet issued
  bool get isPending => isEligible && !isIssued;
  
  /// Whether this is a general rule (not per-session)
  bool get isGeneralRule => ruleType != 'PER_SESSION';
}
```

### StudentStampStatus

```dart
/// Comprehensive stamp status for a student in an activity
class StudentStampStatus {
  final bool hasRules;
  final int totalStampsEarned;
  final int totalStampsPending;
  
  // General stamp (max 1 - first eligible rule wins)
  final bool generalStampEligible;
  final bool generalStampIssued;
  final int? generalStampId;
  final String? generalStampRuleName;
  final DateTime? generalStampEarnedOn;
  
  // Per-session stamps (can stack)
  final int perSessionStampsEligible;
  final int perSessionStampsIssued;
  final int perSessionStampsPending;
  
  final List<StudentRuleStatus> rules;
  
  StudentStampStatus({
    required this.hasRules,
    required this.totalStampsEarned,
    required this.totalStampsPending,
    required this.generalStampEligible,
    required this.generalStampIssued,
    this.generalStampId,
    this.generalStampRuleName,
    this.generalStampEarnedOn,
    required this.perSessionStampsEligible,
    required this.perSessionStampsIssued,
    required this.perSessionStampsPending,
    required this.rules,
  });
  
  factory StudentStampStatus.fromJson(Map<String, dynamic> json) {
    return StudentStampStatus(
      hasRules: json['has_rules'],
      totalStampsEarned: json['total_stamps_earned'],
      totalStampsPending: json['total_stamps_pending'],
      generalStampEligible: json['general_stamp_eligible'],
      generalStampIssued: json['general_stamp_issued'],
      generalStampId: json['general_stamp_id'],
      generalStampRuleName: json['general_stamp_rule_name'],
      generalStampEarnedOn: json['general_stamp_earned_on'] != null
          ? DateTime.parse(json['general_stamp_earned_on'])
          : null,
      perSessionStampsEligible: json['per_session_stamps_eligible'],
      perSessionStampsIssued: json['per_session_stamps_issued'],
      perSessionStampsPending: json['per_session_stamps_pending'],
      rules: (json['rules'] as List)
          .map((r) => StudentRuleStatus.fromJson(r))
          .toList(),
    );
  }
  
  // Helper getters
  bool get hasEarnedGeneralStamp => generalStampIssued;
  bool get hasAnyStamps => totalStampsEarned > 0;
  bool get hasPendingStamps => totalStampsPending > 0;
  
  List<StudentRuleStatus> get earnedRules => 
      rules.where((r) => r.isIssued).toList();
  
  List<StudentRuleStatus> get pendingRules => 
      rules.where((r) => r.isEligible && !r.isIssued).toList();
  
  List<StudentRuleStatus> get inProgressRules => 
      rules.where((r) => !r.isEligible && !r.isIssued).toList();
}
```

### Updated AttendanceProgress Model

```dart
/// Add the new stamp_status field to existing model
class AttendanceProgress {
  final int activityId;
  final String activityTitle;
  final int totalSessions;
  final int completedSessions;
  final int totalWindows;
  final int attendedWindows;
  final List<SessionProgress> sessions;
  final StudentStampStatus? stampStatus;  // ← NEW FIELD
  
  AttendanceProgress({
    required this.activityId,
    required this.activityTitle,
    required this.totalSessions,
    required this.completedSessions,
    required this.totalWindows,
    required this.attendedWindows,
    required this.sessions,
    this.stampStatus,  // ← OPTIONAL (null if no rules)
  });
  
  factory AttendanceProgress.fromJson(Map<String, dynamic> json) {
    return AttendanceProgress(
      activityId: json['activity_id'],
      activityTitle: json['activity_title'],
      totalSessions: json['total_sessions'],
      completedSessions: json['completed_sessions'],
      totalWindows: json['total_windows'],
      attendedWindows: json['attended_windows'],
      sessions: (json['sessions'] as List)
          .map((s) => SessionProgress.fromJson(s))
          .toList(),
      // Parse new field (may be null)
      stampStatus: json['stamp_status'] != null
          ? StudentStampStatus.fromJson(json['stamp_status'])
          : null,
    );
  }
  
  // Helper getters
  bool get hasStampRules => stampStatus?.hasRules ?? false;
  int get stampsEarned => stampStatus?.totalStampsEarned ?? 0;
  int get stampsPending => stampStatus?.totalStampsPending ?? 0;
}
```

---

## UI Components

### Stamp Progress Card Widget

```dart
class StampProgressCard extends StatelessWidget {
  final StudentStampStatus status;
  
  const StampProgressCard({super.key, required this.status});
  
  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Header with stamp counts
            _buildHeader(context),
            const Divider(height: 24),
            
            // Rule breakdown
            ...status.rules.map((rule) => _buildRuleRow(context, rule)),
          ],
        ),
      ),
    );
  }
  
  Widget _buildHeader(BuildContext context) {
    return Row(
      children: [
        const Icon(Icons.workspace_premium, color: Colors.amber, size: 28),
        const SizedBox(width: 12),
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Stamps',
              style: Theme.of(context).textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.bold,
              ),
            ),
            Text(
              '${status.totalStampsEarned} earned • ${status.totalStampsPending} pending',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ),
      ],
    );
  }
  
  Widget _buildRuleRow(BuildContext context, StudentRuleStatus rule) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: _getRuleBackground(rule),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: _getRuleColor(rule).withOpacity(0.3)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Rule header
          Row(
            children: [
              Icon(_getRuleIcon(rule), size: 20, color: _getRuleColor(rule)),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  rule.ruleName,
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
              _buildRuleTypeBadge(rule.ruleType),
            ],
          ),
          const SizedBox(height: 8),
          
          // Progress message
          Text(
            rule.progressMessage,
            style: TextStyle(
              color: _getRuleColor(rule),
              fontWeight: rule.isEligible ? FontWeight.w500 : FontWeight.normal,
            ),
          ),
          
          // Show earned date if issued
          if (rule.isIssued && rule.earnedOn != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                'Earned on ${_formatDate(rule.earnedOn!)}',
                style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Colors.green,
                ),
              ),
            ),
        ],
      ),
    );
  }
  
  Color _getRuleBackground(StudentRuleStatus rule) {
    if (rule.isIssued) return Colors.green.withOpacity(0.08);
    if (rule.isEligible) return Colors.orange.withOpacity(0.08);
    return Colors.grey.withOpacity(0.05);
  }
  
  Color _getRuleColor(StudentRuleStatus rule) {
    if (rule.isIssued) return Colors.green;
    if (rule.isEligible) return Colors.orange;
    return Colors.grey.shade600;
  }
  
  IconData _getRuleIcon(StudentRuleStatus rule) {
    if (rule.isIssued) return Icons.check_circle;
    if (rule.isEligible) return Icons.pending;
    return Icons.radio_button_unchecked;
  }
  
  Widget _buildRuleTypeBadge(String type) {
    final label = switch (type) {
      'ALL_SESSIONS' => 'All Sessions',
      'SESSION_RANGE' => 'Range',
      'PER_SESSION' => 'Per Session',
      'MANUAL' => 'Manual',
      _ => type,
    };
    
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: Colors.blue.withOpacity(0.1),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        label,
        style: const TextStyle(
          color: Colors.blue,
          fontSize: 11,
          fontWeight: FontWeight.w500,
        ),
      ),
    );
  }
  
  String _formatDate(DateTime date) {
    return '${date.day}/${date.month}/${date.year}';
  }
}
```

### Integration in Progress Screen

```dart
class ActivityProgressScreen extends StatelessWidget {
  final AttendanceProgress progress;
  
  const ActivityProgressScreen({super.key, required this.progress});
  
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(progress.activityTitle)),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // Attendance summary
          _buildAttendanceSummary(context),
          const SizedBox(height: 16),
          
          // Stamp progress (only if rules exist)
          if (progress.stampStatus != null && progress.stampStatus!.hasRules) ...[
            StampProgressCard(status: progress.stampStatus!),
            const SizedBox(height: 16),
          ],
          
          // Session list
          Text(
            'Sessions',
            style: Theme.of(context).textTheme.titleMedium,
          ),
          const SizedBox(height: 8),
          ...progress.sessions.map((s) => _buildSessionTile(context, s)),
        ],
      ),
    );
  }
  
  Widget _buildAttendanceSummary(BuildContext context) {
    final percentage = progress.totalSessions > 0
        ? progress.completedSessions / progress.totalSessions
        : 0.0;
    
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          children: [
            Text(
              '${progress.completedSessions}/${progress.totalSessions}',
              style: const TextStyle(
                fontSize: 48,
                fontWeight: FontWeight.bold,
              ),
            ),
            const Text('Sessions Completed'),
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: percentage,
                minHeight: 8,
                backgroundColor: Colors.grey.shade200,
              ),
            ),
          ],
        ),
      ),
    );
  }
  
  Widget _buildSessionTile(BuildContext context, SessionProgress session) {
    return ListTile(
      leading: Icon(
        session.isComplete ? Icons.check_circle : Icons.circle_outlined,
        color: session.isComplete ? Colors.green : Colors.grey,
      ),
      title: Text(session.sessionTitle ?? 'Session ${session.sessionNumber}'),
      subtitle: Text('${session.attendedWindows}/${session.totalWindows} windows'),
    );
  }
}
```

---

## Progress Message Examples

### ALL_SESSIONS Rule

| Completed | Total | Message |
|-----------|-------|---------|
| 4 | 4 | ✅ Eligible! Attended all 4 sessions |
| 2 | 4 | Attended 2/4 sessions. Need 2 more |
| 0 | 4 | Attended 0/4 sessions. Need 4 more |
| N/A (issued) | N/A | ✅ Stamp earned! |

### SESSION_RANGE Rule (e.g., min 2, max 4)

| Completed | Message |
|-----------|---------|
| 3 | ✅ Eligible! Attended 3 sessions (minimum: 2) |
| 1 | Attended 1/4 sessions. Need 1 more for minimum |
| 0 | Attended 0/4 sessions. Need 2 more for minimum |

### PER_SESSION Rule

| Eligible Sessions | Issued | Message |
|-------------------|--------|---------|
| 3 | 0 | ✅ Eligible for 3 session stamp(s) |
| 3 | 2 | ✅ Eligible for 3 session stamp(s) (2 issued, 1 pending) |
| 0 | 0 | No sessions completed yet |

### MANUAL Rule

| Status | Message |
|--------|---------|
| Not issued | Manual stamp - issued by president |
| Issued | ✅ Stamp earned! |

---

## Stamp Rule Types Reference

| Rule Type | Description | Eligibility Criteria |
|-----------|-------------|----------------------|
| `ALL_SESSIONS` | Must attend every session | completedSessions == totalSessions |
| `SESSION_RANGE` | Must attend within min-max range | min ≤ completedSessions ≤ max |
| `PER_SESSION` | One stamp per session attended | 1 stamp per completed session |
| `MANUAL` | Manually issued by president | Never auto-eligible |

### Deduplication Logic

**General Stamps** (ALL_SESSIONS, SESSION_RANGE, MANUAL):
- Maximum **1 general stamp** per student per activity
- First eligible rule wins (ordered by `display_order`)
- Once a general stamp is issued, other general rules show "General stamp already issued"

**Per-Session Stamps**:
- One stamp per completed session
- Multiple PER_SESSION rules can stack
- Each rule is evaluated independently

---

## Migration Checklist

### Models
- [ ] Add `StudentRuleStatus` class
- [ ] Add `StudentStampStatus` class
- [ ] Update `AttendanceProgress` with optional `stampStatus` field
- [ ] Update `AttendanceProgress.fromJson()` to parse `stamp_status`

### Widgets
- [ ] Create `StampProgressCard` widget
- [ ] Update progress screen to conditionally show stamp card

### Testing
- [ ] Test with activity that has stamp rules
- [ ] Test with activity without stamp rules (`stamp_status: null`)
- [ ] Test different rule types (ALL_SESSIONS, PER_SESSION, etc.)
- [ ] Test earned vs pending vs not-eligible states
- [ ] Verify progress messages are clear and helpful

### Edge Cases
- [ ] Handle `stamp_status: null` gracefully
- [ ] Handle empty `rules` array
- [ ] Handle `earned_on: null` for pending stamps
