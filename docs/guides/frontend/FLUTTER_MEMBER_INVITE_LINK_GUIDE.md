# Flutter Member Invite Link Implementation Guide

> **Feature**: Organization Member Priority Invite Links  
> **Backend Status**: ✅ Complete  
> **Date**: January 31, 2026

---

## 📋 Table of Contents

1. [Feature Overview](#feature-overview)
2. [API Endpoints Reference](#api-endpoints-reference)
3. [Data Models](#data-models)
4. [President Side — Invite Management UI](#president-side-invite-management-ui)
5. [Student Side — Using Invite Links](#student-side-using-invite-links)
6. [Deep Link Handling](#deep-link-handling)
7. [State Management](#state-management)
8. [Code Examples](#code-examples)
9. [President UI](#president-ui)
10. [Error Handling](#error-handling)
11. [Testing Scenarios](#testing-scenarios)

---

## 🎯 Feature Overview

### What Is This Feature?

Presidents can generate a **secret invite link** for their organization's activities. When organization members use this link to register, they receive **priority placement** and rank higher than non-members in the registration queue.

### Key Points

| Aspect | Details |
|--------|---------|
| **Who can generate?** | President (or VP) of the organization |
| **Who can use?** | Active org members only (President, VP, Member roles) |
| **Priority boost** | Member invite users rank **highest** in priority finalization |
| **Non-members using link** | Blocked with clear error message |
| **Link expiry** | Valid until registration closes |
| **Regenerate behavior** | Old link becomes invalid immediately |

### Priority Hierarchy (Highest to Lowest)

When registration closes for a priority activity, the final order is:

1. 🥇 **Org members with invite link** (`used_member_invite=true`)
2. 🥈 **Priority department students** (if `priority_departments` is set)
3. 🥉 **Regular registrations**
4. Within each tier: First-come-first-served (FCFS)

---

## 📡 API Endpoints Reference

### President Endpoints

#### 1. Generate/Regenerate Invite Link

```
POST /activities/{activity_id}/member-invite
```

**Authorization**: President or Admin of the activity's organization

**Response** (201 Created):
```json
{
  "invite_token": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "invite_url": "https://cams.app/activities/123/register?invite=a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "created_at": "2026-01-31T10:00:00Z",
  "message": "New invite link generated. Previous link (if any) is now invalid."
}
```

**Error Responses**:
| Status | Condition |
|--------|-----------|
| 400 | Activity not in PUBLISHED status |
| 400 | Registration already closed |
| 403 | User is not president/admin of this organization |
| 404 | Activity not found |

---

#### 2. Get Current Invite Link Info

```
GET /activities/{activity_id}/member-invite
```

**Authorization**: President or Admin of the activity's organization

**Response** (200 OK) — When invite exists:
```json
{
  "has_invite": true,
  "invite_token": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "invite_url": "https://cams.app/activities/123/register?invite=a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "created_at": "2026-01-31T10:00:00Z",
  "usage_count": 15
}
```

**Response** (200 OK) — When no invite exists:
```json
{
  "has_invite": false,
  "invite_token": null,
  "invite_url": null,
  "created_at": null,
  "usage_count": 0
}
```

---

#### 3. Revoke Invite Link

```
DELETE /activities/{activity_id}/member-invite
```

**Authorization**: President or Admin of the activity's organization

**Response** (200 OK):
```json
{
  "message": "Invite link revoked successfully"
}
```

**Error Response**:
| Status | Condition |
|--------|-----------|
| 400 | No invite link exists to revoke |

---

### Student Registration (Modified)

#### Register with Invite Link

```
POST /activities/{activity_id}/register?invite={token}
```

The existing registration endpoint now accepts an optional `invite` query parameter.

**Successful Response** (with invite):
```json
{
  "status": "REGISTERED",
  "ticket_number": 42,
  "registered_at": "2026-01-31T14:30:00Z",
  "activity_id": 123,
  "student_id": 456,
  "message": "Successfully registered with organization member priority!",
  "is_priority_activity": false,
  "is_student_priority": false,
  "final_position_at": null,
  "used_member_invite": true
}
```

**Error Responses for Invite**:
| Status | Message | Condition |
|--------|---------|-----------|
| 400 | "Invalid or expired invite link." | Token doesn't match or was revoked |
| 400 | "This activity does not have an active invite link." | No invite token set |
| 400 | "This invite link is only for organization members. You must be a member of the organizing group to use this link." | Student is not an org member |

---

## 📦 Data Models

### Dart Models

```dart
/// Response when generating/regenerating an invite link
class MemberInviteResponse {
  final String inviteToken;
  final String inviteUrl;
  final DateTime createdAt;
  final String? message;

  MemberInviteResponse({
    required this.inviteToken,
    required this.inviteUrl,
    required this.createdAt,
    this.message,
  });

  factory MemberInviteResponse.fromJson(Map<String, dynamic> json) {
    return MemberInviteResponse(
      inviteToken: json['invite_token'],
      inviteUrl: json['invite_url'],
      createdAt: DateTime.parse(json['created_at']),
      message: json['message'],
    );
  }
}

/// Response when getting invite link info
class MemberInviteInfoResponse {
  final bool hasInvite;
  final String? inviteToken;
  final String? inviteUrl;
  final DateTime? createdAt;
  final int usageCount;

  MemberInviteInfoResponse({
    required this.hasInvite,
    this.inviteToken,
    this.inviteUrl,
    this.createdAt,
    required this.usageCount,
  });

  factory MemberInviteInfoResponse.fromJson(Map<String, dynamic> json) {
    return MemberInviteInfoResponse(
      hasInvite: json['has_invite'],
      inviteToken: json['invite_token'],
      inviteUrl: json['invite_url'],
      createdAt: json['created_at'] != null 
          ? DateTime.parse(json['created_at']) 
          : null,
      usageCount: json['usage_count'] ?? 0,
    );
  }
}

/// Response when revoking invite link
class MemberInviteRevokeResponse {
  final String message;

  MemberInviteRevokeResponse({required this.message});

  factory MemberInviteRevokeResponse.fromJson(Map<String, dynamic> json) {
    return MemberInviteRevokeResponse(
      message: json['message'],
    );
  }
}
```

### Updated Registration Response

Add `usedMemberInvite` to your existing registration response model:

```dart
class RegistrationAtomicResponse {
  final String status;
  final int ticketNumber;
  final int? waitlistPosition;
  final DateTime registeredAt;
  final int activityId;
  final int studentId;
  final String message;
  final bool isPriorityActivity;
  final bool isStudentPriority;
  final DateTime? finalPositionAt;
  
  // NEW FIELD
  final bool usedMemberInvite;

  RegistrationAtomicResponse({
    required this.status,
    required this.ticketNumber,
    this.waitlistPosition,
    required this.registeredAt,
    required this.activityId,
    required this.studentId,
    required this.message,
    required this.isPriorityActivity,
    required this.isStudentPriority,
    this.finalPositionAt,
    required this.usedMemberInvite,
  });

  factory RegistrationAtomicResponse.fromJson(Map<String, dynamic> json) {
    return RegistrationAtomicResponse(
      status: json['status'],
      ticketNumber: json['ticket_number'],
      waitlistPosition: json['waitlist_position'],
      registeredAt: DateTime.parse(json['registered_at']),
      activityId: json['activity_id'],
      studentId: json['student_id'],
      message: json['message'],
      isPriorityActivity: json['is_priority_activity'] ?? false,
      isStudentPriority: json['is_student_priority'] ?? false,
      finalPositionAt: json['final_position_at'] != null
          ? DateTime.parse(json['final_position_at'])
          : null,
      usedMemberInvite: json['used_member_invite'] ?? false,
    );
  }
}
```

---

## 👑 President Side — Invite Management UI

### Where to Add This Feature

Add a **"Member Invite"** section to the **Activity Detail/Management** screen that presidents see when viewing their organization's activities.

### UI States

#### State 1: No Invite Link Exists

```
┌─────────────────────────────────────────────────────────────┐
│  🔗 MEMBER INVITE LINK                                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  Share a secret link with your organization members.         │
│  Members who register through this link get priority         │
│  placement in the registration queue.                        │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │           [🔗 Generate Invite Link]                 │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  ℹ️ Only active members of your organization can use this   │
│     link. Non-members will be blocked.                       │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

#### State 2: Invite Link Active

```
┌─────────────────────────────────────────────────────────────┐
│  🔗 MEMBER INVITE LINK                                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ✅ Invite link is active                                    │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ https://cams.app/activities/123/register?invite=... │    │
│  │                                          [📋 Copy]  │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  📊 Usage: 15 members registered with this link             │
│  🕐 Created: Jan 31, 2026 at 10:00 AM                       │
│                                                              │
│  ┌──────────────────┐  ┌───────────────────────────────┐    │
│  │  [🔄 Regenerate] │  │  [🗑️ Revoke Link]            │    │
│  └──────────────────┘  └───────────────────────────────┘    │
│                                                              │
│  ⚠️ Regenerating will invalidate the current link.          │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

#### State 3: Registration Closed (Read-Only)

```
┌─────────────────────────────────────────────────────────────┐
│  🔗 MEMBER INVITE LINK                                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ⏱️ Registration has closed                                  │
│                                                              │
│  📊 Final Stats:                                             │
│  • 15 members registered using the invite link               │
│  • Link was created on Jan 31, 2026                          │
│                                                              │
│  ℹ️ Invite links cannot be modified after registration       │
│     closes.                                                  │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### Sharing Options

When the president taps "Copy", also consider offering:

```
┌─────────────────────────────────────────────────────────────┐
│  📤 SHARE INVITE LINK                                        │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  [📋 Copy Link]                                              │
│                                                              │
│  [📱 Share via WhatsApp]                                     │
│                                                              │
│  [💬 Share via LINE]                                         │
│                                                              │
│  [📧 Share via Email]                                        │
│                                                              │
│  [📤 More Options...]                                        │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

**Pre-filled message template:**

```
🎉 Exclusive Member Registration!

As a member of [Organization Name], you get priority access to register for:

📌 [Activity Title]
📅 [Start Date]
📍 [Location]

Register here (members only):
[Invite URL]

This link is only for organization members. Register early to secure your spot!
```

---

## 📱 Student Side — Using Invite Links

### Flow 1: Opening Invite Link (Deep Link)

When a student opens the invite URL:

```
User taps invite link
        ↓
   App opens via deep link
        ↓
   Parse invite token from URL
        ↓
   Navigate to Activity Detail screen
        ↓
   Show special "Member Registration" UI
        ↓
   Student taps "Register with Priority"
        ↓
   POST /activities/{id}/register?invite={token}
        ↓
   ┌─────────────┬─────────────────────────────┐
   │  Success    │  Show success with          │
   │             │  "Registered with priority" │
   └─────────────┴─────────────────────────────┘
   ┌─────────────┬─────────────────────────────┐
   │  Not Member │  Show error: "This link is  │
   │             │  only for org members"      │
   └─────────────┴─────────────────────────────┘
   ┌─────────────┬─────────────────────────────┐
   │  Invalid    │  Show error: "Invalid or    │
   │  Token      │  expired invite link"       │
   └─────────────┴─────────────────────────────┘
```

### Student UI — Activity Detail with Invite

When arriving via invite link, show a special banner:

```
┌─────────────────────────────────────────────────────────────┐
│  ⭐ MEMBER PRIORITY ACCESS                                   │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  You're registering as a member of [Organization Name].     │
│  Members get priority placement in the registration queue!  │
│                                                              │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│                    AI Workshop 2026                          │
│                    by Tech Club                              │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  📅 Feb 20, 2026 • 9:00 AM - 5:00 PM                        │
│  📍 Building A, Room 101                                    │
│  👥 45/50 registered                                        │
│                                                              │
│  [Description...]                                            │
│                                                              │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │       [⭐ Register with Member Priority]            │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### Success Screen

```
┌─────────────────────────────────────────────────────────────┐
│                                                              │
│                          ✅                                  │
│                                                              │
│              Successfully Registered!                        │
│                                                              │
│         with Organization Member Priority                    │
│                                                              │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  🎫 Ticket #42                                               │
│  📅 AI Workshop 2026                                         │
│  🕐 Feb 20, 2026 • 9:00 AM                                  │
│                                                              │
│  ⭐ You registered through the member invite link.          │
│     You'll rank higher than regular registrations           │
│     when positions are finalized.                            │
│                                                              │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│              [View My Registrations]                         │
│                                                              │
│                    [Done]                                    │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## 🔗 Deep Link Handling

### URL Format

```
https://cams.app/activities/{activity_id}/register?invite={token}
```

**Example:**
```
https://cams.app/activities/123/register?invite=a1b2c3d4-e5f6-7890-abcd-ef1234567890
```

### Flutter Deep Link Setup

#### 1. Configure `AndroidManifest.xml`

```xml
<intent-filter android:autoVerify="true">
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data
        android:scheme="https"
        android:host="cams.app"
        android:pathPrefix="/activities" />
</intent-filter>
```

#### 2. Configure iOS `Info.plist`

```xml
<key>CFBundleURLTypes</key>
<array>
    <dict>
        <key>CFBundleURLSchemes</key>
        <array>
            <string>cams</string>
        </array>
    </dict>
</array>
<key>FlutterDeepLinkingEnabled</key>
<true/>
```

#### 3. Handle Deep Link in Flutter

```dart
import 'package:go_router/go_router.dart';

final router = GoRouter(
  routes: [
    // ... other routes ...
    
    // Handle invite deep links
    GoRoute(
      path: '/activities/:activityId/register',
      builder: (context, state) {
        final activityId = int.parse(state.pathParameters['activityId']!);
        final inviteToken = state.uri.queryParameters['invite'];
        
        return ActivityDetailScreen(
          activityId: activityId,
          inviteToken: inviteToken, // Pass to screen
        );
      },
    ),
  ],
);
```

#### 4. Store Invite Token for Registration

```dart
class ActivityDetailScreen extends StatefulWidget {
  final int activityId;
  final String? inviteToken; // From deep link

  const ActivityDetailScreen({
    required this.activityId,
    this.inviteToken,
  });

  @override
  State<ActivityDetailScreen> createState() => _ActivityDetailScreenState();
}

class _ActivityDetailScreenState extends State<ActivityDetailScreen> {
  bool get hasInviteToken => widget.inviteToken != null;

  Future<void> _registerWithInvite() async {
    try {
      final response = await registrationService.register(
        activityId: widget.activityId,
        inviteToken: widget.inviteToken, // Pass token to API
      );
      
      if (response.usedMemberInvite) {
        _showSuccessWithPriority(response);
      } else {
        _showRegularSuccess(response);
      }
    } on ApiException catch (e) {
      _showError(e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      // ... activity details ...
      
      // Show special banner if arrived via invite
      if (hasInviteToken)
        MemberPriorityBanner(),
      
      // ... rest of UI ...
      
      // Register button
      ElevatedButton(
        onPressed: _registerWithInvite,
        child: Text(hasInviteToken 
            ? '⭐ Register with Member Priority' 
            : 'Register'),
      ),
    );
  }
}
```

---

## 🗂️ State Management

### Provider/Riverpod Example

```dart
// State for member invite management (President view)
class MemberInviteState {
  final bool isLoading;
  final MemberInviteInfoResponse? inviteInfo;
  final String? error;

  MemberInviteState({
    this.isLoading = false,
    this.inviteInfo,
    this.error,
  });

  MemberInviteState copyWith({
    bool? isLoading,
    MemberInviteInfoResponse? inviteInfo,
    String? error,
  }) {
    return MemberInviteState(
      isLoading: isLoading ?? this.isLoading,
      inviteInfo: inviteInfo ?? this.inviteInfo,
      error: error,
    );
  }
}

// Notifier
class MemberInviteNotifier extends StateNotifier<MemberInviteState> {
  final MemberInviteService _service;
  final int activityId;

  MemberInviteNotifier(this._service, this.activityId) 
      : super(MemberInviteState()) {
    loadInviteInfo();
  }

  Future<void> loadInviteInfo() async {
    state = state.copyWith(isLoading: true, error: null);
    try {
      final info = await _service.getInviteInfo(activityId);
      state = state.copyWith(isLoading: false, inviteInfo: info);
    } catch (e) {
      state = state.copyWith(isLoading: false, error: e.toString());
    }
  }

  Future<void> generateInvite() async {
    state = state.copyWith(isLoading: true, error: null);
    try {
      final response = await _service.generateInvite(activityId);
      // Reload info after generating
      await loadInviteInfo();
    } catch (e) {
      state = state.copyWith(isLoading: false, error: e.toString());
    }
  }

  Future<void> revokeInvite() async {
    state = state.copyWith(isLoading: true, error: null);
    try {
      await _service.revokeInvite(activityId);
      // Reload info after revoking
      await loadInviteInfo();
    } catch (e) {
      state = state.copyWith(isLoading: false, error: e.toString());
    }
  }
}
```

---

## 💻 Code Examples

### API Service

```dart
class MemberInviteService {
  final ApiClient _client;

  MemberInviteService(this._client);

  /// Generate or regenerate invite link
  Future<MemberInviteResponse> generateInvite(int activityId) async {
    final response = await _client.post(
      '/activities/$activityId/member-invite',
    );
    return MemberInviteResponse.fromJson(response.data);
  }

  /// Get current invite info
  Future<MemberInviteInfoResponse> getInviteInfo(int activityId) async {
    final response = await _client.get(
      '/activities/$activityId/member-invite',
    );
    return MemberInviteInfoResponse.fromJson(response.data);
  }

  /// Revoke invite link
  Future<MemberInviteRevokeResponse> revokeInvite(int activityId) async {
    final response = await _client.delete(
      '/activities/$activityId/member-invite',
    );
    return MemberInviteRevokeResponse.fromJson(response.data);
  }
}
```

### Updated Registration Service

```dart
class RegistrationService {
  final ApiClient _client;

  RegistrationService(this._client);

  /// Register for activity, optionally with invite token
  Future<RegistrationAtomicResponse> register({
    required int activityId,
    String? inviteToken,
  }) async {
    // Build URL with optional invite query param
    String url = '/activities/$activityId/register';
    if (inviteToken != null) {
      url += '?invite=${Uri.encodeComponent(inviteToken)}';
    }

    final response = await _client.post(url);
    return RegistrationAtomicResponse.fromJson(response.data);
  }
}
```

### Member Invite Card Widget

```dart
class MemberInviteCard extends ConsumerWidget {
  final int activityId;
  final bool isRegistrationClosed;

  const MemberInviteCard({
    required this.activityId,
    required this.isRegistrationClosed,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(memberInviteProvider(activityId));

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Header
            Row(
              children: [
                Icon(Icons.link, color: Colors.blue),
                SizedBox(width: 8),
                Text(
                  'Member Invite Link',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ],
            ),
            SizedBox(height: 16),

            // Content based on state
            if (state.isLoading)
              Center(child: CircularProgressIndicator())
            else if (state.error != null)
              _buildError(state.error!)
            else if (state.inviteInfo?.hasInvite == true)
              _buildActiveInvite(context, ref, state.inviteInfo!)
            else
              _buildNoInvite(context, ref),
          ],
        ),
      ),
    );
  }

  Widget _buildNoInvite(BuildContext context, WidgetRef ref) {
    if (isRegistrationClosed) {
      return Text('No invite link was created for this activity.');
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Share a secret link with your organization members. '
          'Members who register through this link get priority placement.',
        ),
        SizedBox(height: 16),
        SizedBox(
          width: double.infinity,
          child: ElevatedButton.icon(
            onPressed: () {
              ref.read(memberInviteProvider(activityId).notifier)
                  .generateInvite();
            },
            icon: Icon(Icons.add_link),
            label: Text('Generate Invite Link'),
          ),
        ),
      ],
    );
  }

  Widget _buildActiveInvite(
    BuildContext context,
    WidgetRef ref,
    MemberInviteInfoResponse info,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // Status
        Container(
          padding: EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          decoration: BoxDecoration(
            color: Colors.green.shade50,
            borderRadius: BorderRadius.circular(20),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.check_circle, color: Colors.green, size: 16),
              SizedBox(width: 4),
              Text('Active', style: TextStyle(color: Colors.green)),
            ],
          ),
        ),
        SizedBox(height: 16),

        // Link display
        Container(
          padding: EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: Colors.grey.shade100,
            borderRadius: BorderRadius.circular(8),
          ),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  info.inviteUrl!,
                  style: TextStyle(fontFamily: 'monospace', fontSize: 12),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              IconButton(
                icon: Icon(Icons.copy),
                onPressed: () => _copyToClipboard(context, info.inviteUrl!),
                tooltip: 'Copy link',
              ),
              IconButton(
                icon: Icon(Icons.share),
                onPressed: () => _shareLink(info.inviteUrl!),
                tooltip: 'Share',
              ),
            ],
          ),
        ),
        SizedBox(height: 12),

        // Stats
        Text('📊 ${info.usageCount} members registered with this link'),
        Text('🕐 Created: ${_formatDate(info.createdAt!)}'),
        SizedBox(height: 16),

        // Actions (only if registration still open)
        if (!isRegistrationClosed)
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: () => _confirmRegenerate(context, ref),
                  icon: Icon(Icons.refresh),
                  label: Text('Regenerate'),
                ),
              ),
              SizedBox(width: 8),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: () => _confirmRevoke(context, ref),
                  icon: Icon(Icons.delete_outline),
                  label: Text('Revoke'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: Colors.red,
                  ),
                ),
              ),
            ],
          ),
      ],
    );
  }

  void _copyToClipboard(BuildContext context, String url) {
    Clipboard.setData(ClipboardData(text: url));
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Link copied to clipboard')),
    );
  }

  void _shareLink(String url) {
    Share.share(
      'Register for our activity with priority access!\n\n$url',
      subject: 'Member Invite Link',
    );
  }

  void _confirmRegenerate(BuildContext context, WidgetRef ref) {
    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('Regenerate Link?'),
        content: Text(
          'This will invalidate the current link. '
          'Anyone with the old link will no longer be able to use it.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () {
              Navigator.pop(context);
              ref.read(memberInviteProvider(activityId).notifier)
                  .generateInvite();
            },
            child: Text('Regenerate'),
          ),
        ],
      ),
    );
  }

  void _confirmRevoke(BuildContext context, WidgetRef ref) {
    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('Revoke Link?'),
        content: Text(
          'This will deactivate the invite link permanently. '
          'You can generate a new link later.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () {
              Navigator.pop(context);
              ref.read(memberInviteProvider(activityId).notifier)
                  .revokeInvite();
            },
            style: ElevatedButton.styleFrom(backgroundColor: Colors.red),
            child: Text('Revoke'),
          ),
        ],
      ),
    );
  }

  String _formatDate(DateTime date) {
    return '${date.day}/${date.month}/${date.year} at ${date.hour}:${date.minute.toString().padLeft(2, '0')}';
  }

  Widget _buildError(String error) {
    return Container(
      padding: EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.red.shade50,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(Icons.error_outline, color: Colors.red),
          SizedBox(width: 8),
          Expanded(child: Text(error)),
        ],
      ),
    );
  }
}
```

---

## ❌ Error Handling

### Error Messages to Display

| API Error | User-Friendly Message |
|-----------|----------------------|
| "Invalid or expired invite link." | "This invite link is no longer valid. Please ask the organization for a new link." |
| "This invite link is only for organization members." | "Only members of [Org Name] can use this link. Contact the organization if you believe this is an error." |
| "This activity does not have an active invite link." | "This invite link has been deactivated." |
| "Registration has closed." | "Sorry, registration for this activity has closed." |
| "Activity is full" | "This activity is full. You've been added to the waitlist." |

### Error UI Component

```dart
class InviteErrorScreen extends StatelessWidget {
  final String errorMessage;
  final VoidCallback? onRetry;
  final VoidCallback onGoBack;

  const InviteErrorScreen({
    required this.errorMessage,
    this.onRetry,
    required this.onGoBack,
  });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(Icons.error_outline, size: 64, color: Colors.red),
              SizedBox(height: 16),
              Text(
                'Unable to Use Invite Link',
                style: Theme.of(context).textTheme.headlineSmall,
                textAlign: TextAlign.center,
              ),
              SizedBox(height: 8),
              Text(
                errorMessage,
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.grey.shade600),
              ),
              SizedBox(height: 24),
              if (onRetry != null)
                ElevatedButton(
                  onPressed: onRetry,
                  child: Text('Try Again'),
                ),
              SizedBox(height: 8),
              TextButton(
                onPressed: onGoBack,
                child: Text('Go Back'),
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

## 🧪 Testing Scenarios

### President Tests

| Scenario | Expected Behavior |
|----------|-------------------|
| Generate invite for published activity | ✅ Link created, URL displayed |
| Generate invite for draft activity | ❌ Error: "Activity must be published" |
| Generate invite after registration closed | ❌ Error: "Registration has closed" |
| View invite info | ✅ Shows link, usage count, created date |
| Regenerate link | ✅ New token, old one invalid |
| Revoke link | ✅ Link deactivated, shows "No invite" state |
| Copy link | ✅ Copied to clipboard with feedback |
| Share link | ✅ Share sheet opens with pre-filled message |

### Student Tests

| Scenario | Expected Behavior |
|----------|-------------------|
| Org member opens valid invite link | ✅ Special banner shown, can register with priority |
| Org member registers via invite | ✅ Success: "Registered with organization member priority!" |
| Non-member opens invite link | ✅ Can view activity, but registration fails with error |
| Non-member tries to register with invite | ❌ Error: "Only for organization members" |
| Student opens expired/revoked link | ❌ Error: "Invalid or expired invite link" |
| Student already registered tries invite | ❌ Error: "Already registered" (existing behavior) |
| Invite used when activity full | ⚠️ Added to waitlist with member priority |

### Deep Link Tests

| Scenario | Expected Behavior |
|----------|-------------------|
| Open valid deep link while logged in | ✅ Navigate to activity detail with invite banner |
| Open valid deep link while logged out | ✅ Navigate to login, then to activity with invite |
| Open malformed URL | ✅ Graceful error, navigate to home |
| Open link for non-existent activity | ✅ Error: "Activity not found" |

---

## 📝 Checklist for Implementation

### Models
- [ ] Add `MemberInviteResponse` model
- [ ] Add `MemberInviteInfoResponse` model  
- [ ] Add `MemberInviteRevokeResponse` model
- [ ] Update `RegistrationAtomicResponse` to include `usedMemberInvite`

### API Service
- [ ] Add `generateInvite(activityId)` method
- [ ] Add `getInviteInfo(activityId)` method
- [ ] Add `revokeInvite(activityId)` method
- [ ] Update `register()` to accept optional `inviteToken`

### President UI
- [ ] Add `MemberInviteCard` widget to activity management screen
- [ ] Implement generate invite flow
- [ ] Implement copy/share functionality
- [ ] Implement regenerate with confirmation
- [ ] Implement revoke with confirmation
- [ ] Handle registration closed state (read-only)

### Student UI
- [ ] Add `MemberPriorityBanner` widget
- [ ] Update registration button when invite token present
- [ ] Update success screen for priority registration
- [ ] Handle invite-specific errors

### Deep Links
- [ ] Configure Android deep links
- [ ] Configure iOS deep links
- [ ] Handle `/activities/:id/register?invite=` route
- [ ] Store invite token and pass to registration

### State Management
- [ ] Add `MemberInviteState` 
- [ ] Add `MemberInviteNotifier`/Provider
- [ ] Handle loading/error states

### Testing
- [ ] Unit tests for models
- [ ] Unit tests for API service
- [ ] Widget tests for invite card
- [ ] Integration tests for deep links

---

## ❓ FAQ

### Q: What happens if a student opens the invite link but isn't logged in?

Store the deep link URL (with invite token) and redirect after login:
```dart
// Before redirecting to login
await secureStorage.write(key: 'pending_deep_link', value: currentUrl);

// After successful login
final pendingLink = await secureStorage.read(key: 'pending_deep_link');
if (pendingLink != null) {
  await secureStorage.delete(key: 'pending_deep_link');
  context.go(pendingLink);
}
```

### Q: Can multiple invite links exist for one activity?

No. Each activity has at most one active invite token. Generating a new one invalidates the previous.

### Q: How do I know if a student used the invite link?

Check `used_member_invite` field in the registration response and in the registrations list (for president view).

### Q: What if the invite link is shared publicly?

Non-members will be blocked from using it. The API validates org membership before accepting the invite.

---

## 📞 Backend Contact

For API questions or issues, contact the backend team with:
- Endpoint being called
- Request payload
- Response received
- Expected vs actual behavior

**Related Documentation:**
- [Member Invite Implementation Plan](../../features/MEMBER_INVITE_LINK_IMPLEMENTATION_PLAN.md)
- [Priority Registration Guide](FLUTTER_PRIORITY_REGISTRATION_GUIDE.md)
