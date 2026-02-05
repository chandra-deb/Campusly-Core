# Window Management API Guide

## Overview

This guide covers four window management endpoints:
1. **Deactivate** - Temporarily disable scanning (reversible)
2. **Activate** - Re-enable scanning (reverse deactivation)
3. **Extend** - Add more time to the closing period
4. **Delete** - Permanently remove window and all data (irreversible)

---

## 1. Deactivate Window (Temporary)

### Endpoint
```
POST /api/windows/{window_id}/deactivate
```

**Permission Required:** President of the organization

### Use When
- Need to temporarily stop scanning
- Want to pause attendance without losing data
- Plan to reopen the window later

### Request

#### Path Parameter
- `window_id` (int) - The ID of the window to deactivate

#### Headers
```
Authorization: Bearer {jwt_token}
```

### Response (200 OK)

```json
{
  "id": 123,
  "session_id": 45,
  "window_number": 1,
  "qr_token": "abc123xyz",
  "opens_at": "2026-02-06T09:00:00Z",
  "closes_at": "2026-02-06T09:30:00Z",
  "is_active": false,
  "attendance_mode": "STATIC_QR",
  "created_at": "2026-02-05T10:00:00Z"
}
```

### Example Code (Flutter)

```dart
Future<void> deactivateWindow(int windowId) async {
  final token = await getAuthToken();
  
  final response = await http.post(
    Uri.parse('$baseUrl/api/windows/$windowId/deactivate'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
  );
  
  if (response.statusCode == 200) {
    final window = json.decode(response.body);
    print('✅ Window deactivated (is_active: ${window['is_active']})');
  } else {
    throw Exception('Failed to deactivate: ${response.body}');
  }
}
```

---

## 2. Activate Window (Reopen)

### Endpoint
```
POST /api/windows/{window_id}/activate
```

**Permission Required:** President of the organization

### Use When
- Want to reopen a previously deactivated window
- Need to extend scanning period
- Made a mistake and closed too early

### Request

#### Path Parameter
- `window_id` (int) - The ID of the window to activate

#### Headers
```
Authorization: Bearer {jwt_token}
```

### Response (200 OK)

```json
{
  "id": 123,
  "session_id": 45,
  "window_number": 1,
  "qr_token": "abc123xyz",
  "opens_at": "2026-02-06T09:00:00Z",
  "closes_at": "2026-02-06T09:30:00Z",
  "is_active": true,
  "attendance_mode": "STATIC_QR",
  "created_at": "2026-02-05T10:00:00Z"
}
```

### Example Code (Flutter)

```dart
Future<void> activateWindow(int windowId) async {
  final token = await getAuthToken();
  
  final response = await http.post(
    Uri.parse('$baseUrl/api/windows/$windowId/activate'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
  );
  
  if (response.statusCode == 200) {
    final window = json.decode(response.body);
    print('✅ Window activated (is_active: ${window['is_active']})');
  } else {
    throw Exception('Failed to activate: ${response.body}');
  }
}
```

---

## 3. Extend Window (Add Time)

### Endpoint
```
POST /api/windows/{window_id}/extend
```

**Permission Required:** President of the organization

### Use When
- Need more time for students to scan
- Original window duration was too short
- Technical issues delayed scanning
- Want to give latecomers more time

### Request

#### Path Parameter
- `window_id` (int) - The ID of the window to extend

#### Headers
```
Authorization: Bearer {jwt_token}
```

#### Request Body
```json
{
  "additional_minutes": 15
}
```

**Fields:**
- `additional_minutes` (int, 1-120) - Minutes to add to `closes_at`

### Response (200 OK)

```json
{
  "id": 123,
  "session_id": 45,
  "window_number": 1,
  "qr_token": "abc123xyz",
  "opens_at": "2026-02-06T09:00:00Z",
  "closes_at": "2026-02-06T09:45:00Z",
  "is_active": true,
  "attendance_mode": "STATIC_QR",
  "created_at": "2026-02-05T10:00:00Z"
}
```

**Note:** `closes_at` will be updated with the new extended time.

### Example Code (Flutter)

```dart
Future<void> extendWindow(int windowId, int additionalMinutes) async {
  final token = await getAuthToken();
  
  final response = await http.post(
    Uri.parse('$baseUrl/api/windows/$windowId/extend'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
    body: json.encode({
      'additional_minutes': additionalMinutes,
    }),
  );
  
  if (response.statusCode == 200) {
    final window = json.decode(response.body);
    final newClosingTime = DateTime.parse(window['closes_at']);
    print('✅ Window extended to close at $newClosingTime');
  } else {
    throw Exception('Failed to extend: ${response.body}');
  }
}
```

### UI Example - Quick Extend Buttons

```dart
class QuickExtendButtons extends StatelessWidget {
  final int windowId;
  final Function() onExtended;
  
  const QuickExtendButtons({
    required this.windowId,
    required this.onExtended,
  });
  
  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        _buildExtendButton(context, 5, '+ 5 min'),
        SizedBox(width: 8),
        _buildExtendButton(context, 10, '+ 10 min'),
        SizedBox(width: 8),
        _buildExtendButton(context, 15, '+ 15 min'),
      ],
    );
  }
  
  Widget _buildExtendButton(
    BuildContext context,
    int minutes,
    String label,
  ) {
    return ElevatedButton(
      onPressed: () async {
        try {
          await extendWindow(windowId, minutes);
          onExtended();
          
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('Window extended by $minutes minutes'),
              backgroundColor: Colors.green,
            ),
          );
        } catch (e) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('Error: $e'),
              backgroundColor: Colors.red,
            ),
          );
        }
      },
      child: Text(label),
    );
  }
}
```

### Custom Extend Dialog

```dart
void showExtendDialog(BuildContext context, int windowId) {
  int selectedMinutes = 15;
  
  showDialog(
    context: context,
    builder: (context) => StatefulBuilder(
      builder: (context, setState) => AlertDialog(
        title: Text('Extend Window Time'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('Add more time for students to scan:'),
            SizedBox(height: 16),
            DropdownButton<int>(
              value: selectedMinutes,
              items: [5, 10, 15, 20, 30, 45, 60]
                  .map((mins) => DropdownMenuItem(
                        value: mins,
                        child: Text('$mins minutes'),
                      ))
                  .toList(),
              onChanged: (value) {
                if (value != null) {
                  setState(() => selectedMinutes = value);
                }
              },
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () async {
              Navigator.pop(context);
              try {
                await extendWindow(windowId, selectedMinutes);
                
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(
                    content: Text(
                      'Window extended by $selectedMinutes minutes'
                    ),
                  ),
                );
              } catch (e) {
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(
                    content: Text('Error: $e'),
                    backgroundColor: Colors.red,
                  ),
                );
              }
            },
            child: Text('Extend'),
          ),
        ],
      ),
    ),
  );
}
```

---

## 4. Delete Window (Permanent)

### Endpoint

```
DELETE /api/windows/{window_id}
```

**Permission Required:** President of the organization that owns the activity

---

## Request

### Path Parameter
- `window_id` (int) - The ID of the window to delete

### Headers
```
Authorization: Bearer {jwt_token}
```

### No Request Body Needed

---

## Response

### Success (200 OK)

```json
{
  "message": "Window 123 and all related records deleted successfully",
  "deleted_window_id": 123,
  "deleted_checks_count": 45,
  "deleted_scan_logs_count": 12
}
```

**Fields:**
- `message` - Success message
- `deleted_window_id` - ID of the deleted window
- `deleted_checks_count` - Number of student attendance checks that were deleted
- `deleted_scan_logs_count` - Number of volunteer scan logs that were deleted

---

## What Gets Deleted (CASCADE)

When you delete a window, the following records are **automatically deleted**:

1. **The attendance window itself**
2. **All student attendance checks** for that window
3. **All volunteer scan logs** for that window

⚠️ **This action cannot be undone!**

---

## Error Responses

### 404 Not Found
Window doesn't exist:
```json
{
  "detail": "Window with id 123 not found"
}
```

### 403 Forbidden
User is not the president of the organization:
```json
{
  "detail": "You must be the President of the organization to manage attendance windows."
}
```

### 401 Unauthorized
Invalid or missing JWT token:
```json
{
  "detail": "Not authenticated"
}
```

---

## Example Code (Flutter/Dart)

```dart
Future<Map<String, dynamic>> deleteWindow(int windowId) async {
  final token = await getAuthToken(); // Your auth helper
  
  final response = await http.delete(
    Uri.parse('$baseUrl/api/windows/$windowId'),
    headers: {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    },
  );
  
  if (response.statusCode == 200) {
    final data = json.decode(response.body);
    print('✅ ${data['message']}');
    print('Deleted ${data['deleted_checks_count']} attendance checks');
    print('Deleted ${data['deleted_scan_logs_count']} scan logs');
    return data;
  } else if (response.statusCode == 404) {
    throw Exception('Window not found');
  } else if (response.statusCode == 403) {
    throw Exception('Permission denied: Only presidents can delete windows');
  } else {
    throw Exception('Failed to delete window: ${response.body}');
  }
}
```

---

## Usage Tips

### ✅ When to Use
- President wants to remove a mistakenly created window
- Need to clean up test/practice windows
- Window was created with wrong times and needs to be recreated

### ⚠️ Show Confirmation Dialog
Always show a confirmation before deleting:

```dart
void showDeleteConfirmation(BuildContext context, int windowId) {
  showDialog(
    context: context,
    builder: (context) => AlertDialog(
      title: Text('Delete Window?'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('This will permanently delete:'),
          SizedBox(height: 8),
          Text('• The attendance window'),
          Text('• All student scans for this window'),
          Text('• All volunteer scan logs'),
          SizedBox(height: 12),
          Text(
            '⚠️ This action cannot be undone!',
            style: TextStyle(
              color: Colors.red,
              fontWeight: FontWeight.bold,
            ),
          ),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: Text('Cancel'),
        ),
        ElevatedButton(
          onPressed: () async {
            Navigator.pop(context);
            try {
              await deleteWindow(windowId);
              // Show success message
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(content: Text('Window deleted successfully')),
              );
              // Refresh window list
              refreshWindowList();
            } catch (e) {
              // Show error
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text('Error: $e'),
                  backgroundColor: Colors.red,
                ),
              );
            }
          },
          style: ElevatedButton.styleFrom(
            backgroundColor: Colors.red,
          ),
          child: Text('Delete'),
        ),
      ],
    ),
  );
}
```

---

## UI Recommendations

### Delete Button
- Use **red color** to indicate destructive action
- Only show to **presidents**
- Show **only when appropriate** (e.g., not during active scanning)

### Confirmation Dialog
- Clearly list what will be deleted
- Show warning that it's permanent
- Require explicit confirmation

### After Deletion
- Show success message with deletion summary
- Refresh the windows list automatically
- Navigate back if user was viewing the deleted window

---

## Decision Flow

```
Need to manage a window?
    │
    ├─→ Just pause temporarily? → Use DEACTIVATE
    │   (Can reopen later with ACTIVATE)
    │
    ├─→ Need to reopen? → Use ACTIVATE
    │   (Sets is_active = true)
    │
    ├─→ Need more time? → Use EXTEND
    │   (Adds minutes to closes_at)
    │
    └─→ Remove completely? → Use DELETE
        ⚠️ Permanent! Deletes all data!
```

---

## UI Toggle Component Example

```dart
class WindowStatusToggle extends StatelessWidget {
  final int windowId;
  final bool isActive;
  final Function() onStatusChanged;
  
  const WindowStatusToggle({
    required this.windowId,
    required this.isActive,
    required this.onStatusChanged,
  });
  
  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Text(isActive ? 'Active' : 'Inactive'),
        SizedBox(width: 8),
        Switch(
          value: isActive,
          onChanged: (value) async {
            try {
              if (value) {
                await activateWindow(windowId);
              } else {
                await deactivateWindow(windowId);
              }
              onStatusChanged();
              
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text(
                    value ? 'Window activated' : 'Window deactivated'
                  ),
                ),
              );
            } catch (e) {
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text('Error: $e'),
                  backgroundColor: Colors.red,
                ),
              );
            }
          },
        ),
      ],
    );
  }
}
```

---

## Complete Window Management Widget

```dart
class WindowManagementCard extends StatelessWidget {
  final Map<String, dynamic> window;
  final Function() onRefresh;
  
  const WindowManagementCard({
    required this.window,
    required this.onRefresh,
  });
  
  @override
  Widget build(BuildContext context) {
    final windowId = window['id'];
    final isActive = window['is_active'];
    final closesAt = DateTime.parse(window['closes_at']);
    final now = DateTime.now();
    final isLive = isActive && closesAt.isAfter(now);
    
    return Card(
      child: Padding(
        padding: EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'Window #${window['window_number']}',
                  style: TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                WindowStatusToggle(
                  windowId: windowId,
                  isActive: isActive,
                  onStatusChanged: onRefresh,
                ),
              ],
            ),
            SizedBox(height: 12),
            Text('Opens: ${formatDateTime(window['opens_at'])}'),
            Text('Closes: ${formatDateTime(window['closes_at'])}'),
            
            // Show time remaining if live
            if (isLive) ...[
              SizedBox(height: 8),
              Text(
                'Time remaining: ${_getTimeRemaining(closesAt)}',
                style: TextStyle(
                  color: Colors.orange,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ],
            
            SizedBox(height: 16),
            
            // Action buttons
            Row(
              children: [
                // Quick extend buttons (only if active)
                if (isActive) ...[
                  QuickExtendButtons(
                    windowId: windowId,
                    onExtended: onRefresh,
                  ),
                  SizedBox(width: 8),
                ],
                
                Spacer(),
                
                // Delete button
                IconButton(
                  icon: Icon(Icons.delete, color: Colors.red),
                  onPressed: () => _showDeleteConfirmation(
                    context,
                    windowId,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
  
  String _getTimeRemaining(DateTime closesAt) {
    final remaining = closesAt.difference(DateTime.now());
    if (remaining.inHours > 0) {
      return '${remaining.inHours}h ${remaining.inMinutes % 60}m';
    } else {
      return '${remaining.inMinutes}m';
    }
  }
  
  void _showDeleteConfirmation(BuildContext context, int windowId) {
    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('Delete Window?'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('This will permanently delete:'),
            SizedBox(height: 8),
            Text('• The attendance window'),
            Text('• All student scans'),
            Text('• All volunteer logs'),
            SizedBox(height: 12),
            Text(
              '⚠️ This cannot be undone!',
              style: TextStyle(
                color: Colors.red,
                fontWeight: FontWeight.bold,
              ),
            ),
            SizedBox(height: 8),
            Text(
              'Tip: Use deactivate if you just want to pause.',
              style: TextStyle(
                fontSize: 12,
                fontStyle: FontStyle.italic,
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () async {
              Navigator.pop(context);
              try {
                await deleteWindow(windowId);
                onRefresh();
                
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(content: Text('Window deleted')),
                );
              } catch (e) {
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(
                    content: Text('Error: $e'),
                    backgroundColor: Colors.red,
                  ),
                );
              }
            },
            style: ElevatedButton.styleFrom(
              backgroundColor: Colors.red,
            ),
            child: Text('Delete'),
          ),
        ],
      ),
    );
  }
}
```

---

## Error Handling

All three endpoints share the same error responses:

### 404 Not Found
```json
{
  "detail": "Window with id 123 not found"
}
```

### 403 Forbidden
```json
{
  "detail": "You must be the President of the organization to manage attendance windows."
}
```

### 401 Unauthorized
```json
{
  "detail": "Not authenticated"
}
```

---

## Best Practices

### ✅ Do
- Use **DEACTIVATE** for temporary stops
- Use **ACTIVATE** to reopen windows
- Use **EXTEND** when you need more time
- Use **DELETE** only when absolutely necessary
- Show clear confirmation before DELETE
- Provide quick extend buttons for common durations (5, 10, 15 min)
- Show time remaining for live windows
- Provide toggle UI for activate/deactivate
- Show window status clearly in UI

### ❌ Don't  
- Don't delete when you mean deactivate
- Don't allow deletion without confirmation
- Don't hide the extend option when window is live
- Don't make delete too easy to trigger
- Don't extend by more than necessary (max 120 min)

---

## Common Use Cases

### Scenario 1: Window closing too soon
**Solution:** Use **EXTEND** to add 10-15 minutes

### Scenario 2: Need to pause during technical issues
**Solution:** Use **DEACTIVATE**, fix issue, then **ACTIVATE**

### Scenario 3: Created wrong window by mistake
**Solution:** Use **DELETE** (with confirmation)

### Scenario 4: Want to reopen a closed window
**Solution:** Use **ACTIVATE**

---

## Status Indicator UI

```dart
Widget buildStatusBadge(bool isActive) {
  return Container(
    padding: EdgeInsets.symmetric(horizontal: 12, vertical: 6),
    decoration: BoxDecoration(
      color: isActive ? Colors.green.shade100 : Colors.grey.shade200,
      borderRadius: BorderRadius.circular(12),
    ),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(
          isActive ? Icons.check_circle : Icons.cancel,
          size: 16,
          color: isActive ? Colors.green : Colors.grey,
        ),
        SizedBox(width: 4),
        Text(
          isActive ? 'Active' : 'Inactive',
          style: TextStyle(
            color: isActive ? Colors.green.shade900 : Colors.grey.shade700,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    ),
  );
}
```

---

## Related Endpoints

### Get Window Details
```
GET /api/windows/{window_id}
```
Returns full window object including `is_active` status.

### List Session Windows
```
GET /api/sessions/{session_id}/windows
```
Returns all windows for a session. Filter by `is_active` on frontend.

---

## Summary Table

| Action | Endpoint | Reversible? | Deletes Data? | Max Value |
|--------|----------|-------------|---------------|-----------|
| Deactivate | `POST /windows/{id}/deactivate` | ✅ Yes | ❌ No | - |
| Activate | `POST /windows/{id}/activate` | ✅ Yes | ❌ No | - |
| Extend | `POST /windows/{id}/extend` | ✅ Yes | ❌ No | 120 min |
| Delete | `DELETE /windows/{id}` | ❌ No | ✅ Yes | - |
