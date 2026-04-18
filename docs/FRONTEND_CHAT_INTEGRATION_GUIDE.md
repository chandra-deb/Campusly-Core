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

## 🤝 4. Joining Groups & Synchronizing State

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

## 👮 5. Group Administration & Permissions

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

## 📳 6. Background Handling & Offline Push Notifications

*(Note: The frontend team has opted to ignore Push notification integration for the MVP phase. This section can be revisited later.)*

---

## 📚 7. Recommended Resources
- [TRTC Chat React Native UI Kit (`@tencentcloud/chat-uikit-react-native`) npm package](https://www.npmjs.com/package/@tencentcloud/chat-uikit-react-native)
- [Tencent Chat React Native UI Kit Integration Docs](https://trtc.io/document/56573)
- [Handling UserSig Expiration Events (React Native)](https://trtc.io/document/56573)
