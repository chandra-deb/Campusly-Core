# Frontend Guide: Tencent Chat Integration (TRTC)

This document outlines how the frontend (Mobile/Web) should integrate with the Tencent Real-Time Communication (TRTC) Chat system in the CAMS application.

## 🏗️ 1. Architecture Overview

Our chat system relies on **Tencent Chat Cloud** directly for real-time messaging. The CAMS backend does **not** proxy messages or maintain websocket connections. 

**Backend's Role:**
- acts as the **Authenticator**. It securely generates a dynamic signature (`UserSig`) that allows the frontend to log into the Tencent Chat network.
- synchronizes each CAMS user's global Tencent chat profile from CAMS user data (`name`, `avatar_url`) as part of chat bootstrap and avatar updates.
- handles administrative actions (like muting or removing users) via S2S (Server-to-Server) REST APIs.

**Frontend's Role:**
- Connects directly to the Tencent Chat servers using the React Native UI Kit (`@tencentcloud/chat-uikit-react-native`).
- Sends and receives real-time messages directly through the Tencent SDK.

---

## 🔐 2. Authentication Flow

Because CAMS uses its own authentication system, you must exchange a CAMS JWT token for a **Tencent Chat Auth Payload**.

### Step 1: Fetch Chat Credentials
Call the CAMS backend endpoint (`POST /chat/tencent-auth`) to get your chat credentials.

The auth payload shape stays the same. The backend now performs a best-effort Tencent profile sync before returning the credential so UIKit can resolve display name and avatar from Tencent instead of falling back to the raw `cams_...` ID.

**Response Payload:**
```json
{
  "sdk_app_id": 1400000000, 
  "user_id": "cams_student_12345",
  "user_sig": "eJw1zNE...",
  "expires_in_seconds": 86400
}
```

### Step 2: Store Credentials (Zustand & Secure Storage)
Since the app uses Zustand for state management, you should store the `user_sig` alongside your existing auth tokens in Secure Storage. Expose this state via a dedicated Zustand slice (e.g., `useChatStore`) so it can be easily accessed during app initialization.

### Step 3: Initialize the Tencent SDK
Pass the returned `sdk_app_id`, `user_id`, and your stored `user_sig` into the React Native UIKit (`@tencentcloud/chat-uikit-react-native`).

**Example (Pseudocode):**
```javascript
import { TUILogin } from '@tencentcloud/tui-core';
import { UIKitProvider } from '@tencentcloud/chat-uikit-react-native';

// Login
await TUILogin.login({
  SDKAppID: data.sdk_app_id,
  userID: data.user_id,
  userSig: data.user_sig
});

// Wrap your chat screens in the Provider
<UIKitProvider>
  <ChatScreen />
</UIKitProvider>
```

⚠️ **Important:** The `user_sig` is short-lived. If the SDK emits a token expiration event (e.g., `KICKED_OFF` or `SIG_EXPIRED`), your Zustand store must silently call the CAMS backend again, fetch a fresh `user_sig`, update Secure Storage, and re-login.

### Profile Display Behavior
The frontend should treat Tencent as the chat display source of truth for participant nicknames and avatars.

- Do not try to rewrite `cams_...` IDs into display names locally as the primary solution.
- If a legacy user still appears with `cams_...`, that usually means their Tencent profile has not been backfilled yet.
- The backend includes a backfill path for existing users, so this should converge as users re-authenticate or after ops runs the backfill script.

---

## 🆔 3. Identity & Naming Conventions

The CAMS backend maps our internal database primary keys to deterministic external IDs for Tencent. You will encounter these IDs when joining groups or matching message senders to student profiles.

### User IDs
A user's TRTC ID is a sanitized version of their CAMS User ID, truncated to 32 characters.
- Format: `cams_{original_user_id}`
- Example: `cams_uuid123ab`

These IDs are provider identifiers, not display strings. UIKit should show Tencent nickname/avatar when Tencent profile sync has succeeded.

### Direct Conversation IDs
One-to-one messaging uses Tencent **C2C** conversations, not groups.

- **Target Provider User ID** (`target_provider_user_id`): the raw Tencent user id for the other participant (for example `cams_uuid123ab`)
- **Conversation ID** (`conversation_id`): a Tencent SDK conversation identifier with a `C2C` prefix (for example `C2Ccams_uuid123ab`)

Use the raw `target_provider_user_id` when a Tencent SDK API expects a peer `userID`.
Use `conversation_id` when a Tencent SDK API or UIKit screen expects a conversation identifier.

### Group IDs
Groups are tied to specific CAMS models (Organizations or Activities). The backend automatically handles creating these. When the frontend needs to open a specific chat room, construct or expect the group ID as follows:
- **Activity Chat:** `cams_act_{activity_id}` (e.g., `cams_act_15`)
- **Organization Chat:** `cams_org_{organization_id}` (e.g., `cams_org_4`)

To open an activity chat, you simply instruct the Tencent SDK to load conversation data for group `cams_act_15`.

⚠️ **Warning: Group ID vs. Conversation ID prefixing**
When opening conversations via the SDK's built-in tools, be aware that Tencent uses two different identifiers:
* **Raw Group ID** (`groupID`): This is what the CAMS backend returns (e.g. `cams_act_15`).
* **Conversation ID** (`conversationID`): A UI construct in the SDK that forces a `GROUP` prefix (e.g. `GROUPcams_act_15`).

**Do not prefix the Group ID yourself when calling Raw API functions** (like `getGroupProfile`). If you accidentally pass `GROUPcams_act_15` to a method expecting a raw group ID, it may internally prefix it again (resulting in `GROUPGROUPcams_act_15`) causing an error `10015` (group id format/content is invalid). 

---

## 💬 4. One-to-One Direct Messaging

For MVP, CAMS allows any authenticated active user to start a one-to-one chat with any other active CAMS user.

**Crucial Rule:** Do not try to derive the target Tencent `userID` entirely on the frontend.  
The frontend **must** ask CAMS for the direct-conversation bootstrap payload first.

### Step 1: Call the Direct Conversation Bootstrap Endpoint
Call:
- **`POST /api/chat/direct-conversations/{target_user_id}/ensure`**

Where:
- `target_user_id` is the CAMS user id of the person the current user wants to message

**Response Format:**
```json
{
  "target_user_id": "6a7d4c6e-1234-4567-8901-abcdef123456",
  "target_provider_user_id": "cams_6a7d4c6e_1234_4567_8901_ab",
  "conversation_id": "C2Ccams_6a7d4c6e_1234_4567_8901_ab",
  "target_display_name": "Alice Chen",
  "target_avatar_url": "https://cdn.example.com/avatar.png"
}
```

What the backend is doing here:
- verifies the target user exists and is active
- rejects self-chat
- ensures both users have Tencent identities and profile sync
- returns the exact Tencent C2C identifiers the frontend should use

### Step 2: Open the Tencent C2C Conversation
After calling the CAMS endpoint, open the one-to-one chat in the Tencent SDK/UI Kit using the returned payload.

Use:
- `target_provider_user_id` when the SDK expects the peer `userID`
- `conversation_id` when the SDK expects a `conversationID`

**Important:** Direct chat uses `C2C`, not `GROUP`.

Examples:
- Correct direct conversation id: `C2Ccams_user_123`
- Incorrect direct conversation id: `GROUPcams_user_123`

### Step 3: Send and Receive Messages Normally Through Tencent SDK
Once the C2C conversation is open:
- message sending stays client-to-Tencent
- message receiving stays client-to-Tencent
- CAMS does not proxy the message body

So the architecture is:
1. CAMS resolves the target and returns the correct Tencent identifiers
2. Tencent SDK handles real-time message transport

### Direct Messaging UX Guidance
- The frontend can show `target_display_name` and `target_avatar_url` immediately for faster screen paint.
- Tencent profile data should still be treated as the long-term display source of truth once the conversation loads.
- If the backend returns `400`, treat that as a user-action error. Example: trying to message yourself.
- If the backend returns `404`, treat that as target unavailable or no longer valid.

### Recommended Frontend Flow
1. User taps a `Message` button on another user's profile/card.
2. Frontend calls `POST /api/chat/direct-conversations/{target_user_id}/ensure`.
3. Frontend stores the returned payload in local screen state.
4. Frontend opens the Tencent C2C conversation screen using the returned identifiers.
5. Frontend lets Tencent SDK handle normal message send/receive behavior.

### Example Pseudocode
```javascript
const res = await api.post(`/api/chat/direct-conversations/${targetUserId}/ensure`);
const dm = res.data;

// Example idea only: exact API names depend on the Tencent UIKit wrapper being used.
navigation.navigate("DirectChatScreen", {
  conversationID: dm.conversation_id,
  peerUserID: dm.target_provider_user_id,
  title: dm.target_display_name,
  avatarUrl: dm.target_avatar_url,
});
```

### Error Cases the Frontend Should Handle
- `400 Bad Request`
  - Example meaning: user tried to start a conversation with themselves
- `404 Not Found`
  - Example meaning: target user no longer exists or is inactive
- `401 Unauthorized`
  - The CAMS JWT is missing/expired, or Tencent auth must be refreshed

---

## 🤝 5. Joining Groups & Synchronizing State

**Crucial Rule:** Do not allow users to join groups directly via the Tencent SDK's built-in join methods on the frontend.

To join a group, the frontend **must** call the CAMS backend:
- **`POST /api/chat/groups/activities/{activity_id}/join`**
To leave a group:
- **`POST /api/chat/groups/activities/{activity_id}/leave`**

The backend now synchronizes Tencent membership on both join and leave. Do not call Tencent client group join/leave APIs directly from the frontend.

**Response Format for Join/Leave:**
```json
{
  "external_chat_group_id": "cams_act_15", // <-- THIS IS the exact raw groupID for TIM SDK
  "user_id": "cams_user123...",
  "membership_status": "JOINED", // or "LEFT"
  "updated_at": "2026-04-15T12:00:00Z"
}
```

**Other helpful control-plane read endpoints**:
- **`GET /api/chat/groups/my`**: Lists all groups the current user has officially joined.

**Current MVP Behavior:** 
Currently, the `/join` API is open. Any authenticated student can join any activity group, regardless of whether they have officially registered for that activity or not. In future versions, access rules will be enforced here.

---

## 👮 6. Group Administration & Permissions

**Do not try to administer groups (create, delete, add member, kick member) from the frontend.** 

Tencent's client SDKs allow some group management, but for CAMS, **all group administration is locked down to the Backend S2S API**. 

If a President needs to kick off an activity or mute a user from an Activity chat, they MUST use the CAMS backend endpoints:

- **`POST /api/chat/groups/activities/{activity_id}/ensure`**: Create or retrieve the group mapping (usually triggered when publishing an activity).
- **`DELETE /api/chat/groups/activities/{activity_id}`**: Delete an activity chat group (President/Admin only).
- **`POST /api/chat/groups/organizations/{org_id}/ensure`**: Create or retrieve the organization group mapping.
- **`POST /api/chat/groups/{external_group_id}/members/{user_id}/mute`**: Mute a member (requires moderation verification).
- **`POST /api/chat/groups/{external_group_id}/members/{user_id}/remove`**: Remove a member from a group (requires moderation verification).

**Workflow for a President muting a student:**
1. The frontend hits the CAMS Backend Endpoint (e.g., `POST /api/chat/groups/cams_act_15/members/cams_student123/mute`).
2. The CAMS Backend validates permissions (e.g., "Is the current user the President of this org?").
3. The CAMS Backend calls the Tencent REST API to execute the mute.

Deleting an activity chat group through CAMS now also destroys the mapped Tencent group before local cleanup.

---

## 📳 7. Background Handling & Offline Push Notifications

*(Note: The frontend team has opted to ignore Push notification integration for the MVP phase. This section can be revisited later.)*

---

## 📚 8. Recommended Resources
- [TRTC Chat React Native UI Kit (`@tencentcloud/chat-uikit-react-native`) npm package](https://www.npmjs.com/package/@tencentcloud/chat-uikit-react-native)
- [Tencent Chat React Native UI Kit Integration Docs](https://trtc.io/document/56573)
- [Handling UserSig Expiration Events (React Native)](https://trtc.io/document/56573)
