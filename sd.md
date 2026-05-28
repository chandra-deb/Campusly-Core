Here are the architectural Mermaid diagrams for the topics we discussed. You can copy and paste these directly into your Markdown files (GitHub, Notion, and VS Code support Mermaid out of the box). They are perfect for your project documentation or presentation slides.

### 1. Cloudflare R2 Pre-Signed URL Upload Architecture
*This diagram shows how the system efficiently handles large file uploads (like activity banners) by bypassing the FastAPI backend to save server memory.*

```mermaid
sequenceDiagram
    autonumber
    actor President as Mobile App (President)
    participant API as FastAPI Backend
    participant DB as PostgreSQL
    participant R2 as Cloudflare R2

    President->>API: 1. Request upload URL (auth token, file metadata)
    activate API
    API->>DB: 2. Verify RBAC (Is user President of this Org?)
    DB-->>API: Verified
    API->>API: 3. Generate AWS Boto3 Pre-Signed URL
    API-->>President: 4. Return Pre-Signed URL (expires in 5m)
    deactivate API

    President->>R2: 5. PUT image file directly to Pre-Signed URL
    activate R2
    R2-->>President: 6. 200 OK (Upload Successful)
    deactivate R2

    President->>API: 7. Confirm upload & Send final object key
    activate API
    API->>DB: 8. Save image URL to Activity record
    API-->>President: 9. 200 OK 
    deactivate API
```

### 2. Tencent TRTC Security & Sync Flow (Eventual Consistency)
*This diagram illustrates how you maintain structural authority. Instead of the client joining the chat group directly, the backend pushes them into the group asynchronously after approval.*

```mermaid
sequenceDiagram
    autonumber
    actor President as Mobile App (President)
    participant API as FastAPI Backend
    participant DB as PostgreSQL
    participant Redis as Redis Queue (Stream)
    participant Worker as Background Worker
    participant Tencent as Tencent TRTC Server

    President->>API: 1. Approve Student Registration
    activate API
    API->>DB: 2. Check Capacity & Update status to 'APPROVED'
    API->>Redis: 3. Enqueue task: "add_student_to_trtc_group"
    API-->>President: 4. 200 OK (Immediate UI Response)
    deactivate API

    Note over Worker, Tencent: Asynchronous Processing Layer

    Worker->>Redis: 5. Poll for new tasks
    activate Worker
    Redis-->>Worker: Provide "add_student_to_trtc_group" task
    
    Worker->>Tencent: 6. S2S API: Add Student ID to Activity Group ID
    activate Tencent
    Tencent-->>Worker: 7. 200 OK (Successfully Added)
    deactivate Tencent

    Worker->>DB: 8. Mark sync status 'SUCCESS'
    deactivate Worker
```

### 3. Distributed Setup: Activity Deletion (Handling Side-Effects)
*This diagram shows how you orchestrate complex state cleanup across your database and third-party services safely.*

```mermaid
flowchart TD
    A[President taps 'Delete Activity'] -->|DELETE /activities/{id}| B(FastAPI Server)
    
    subgraph Synchronous [Synchronous API Request]
        B --> C{RBAC Check pass?}
        C -->|Yes| D[Soft Delete Activity in PostgreSQL]
        D --> E[Publish Cleanup Job to Redis Stream]
        E --> F[Return 200 OK to Mobile App]
    end

    subgraph Asynchronous [Background Worker Processing]
        E -.->|Queue Pick-up| G(Background Worker)
        G --> H[Task 1: Call Tencent API to Delete TRTC Group]
        G --> I[Task 2: Call Cloudflare R2 API to Delete Banner Image]
        G --> J[Task 3: Send Notification to Registered Students]
    end

    H --> K((End task safely))
    I --> K
    J --> K

    style Synchronous fill:#f0fdf4,stroke:#16a34a,stroke-width:2px;
    style Asynchronous fill:#fdf4ff,stroke:#ca8a04,stroke-width:2px;
```

### 4. TOTP-Based Rotating QR Attendance Architecture
*This diagram explains how the high-security volunteer check-in system works without destroying the server with constant network requests.*

```mermaid
sequenceDiagram
    autonumber
    actor Vol as Volunteer App
    participant API as FastAPI Backend
    actor Student as Student App (Attendee)

    %% Setup Phase
    Vol->>API: 1. Request to open Attendance Session
    activate API
    API->>API: 2. Generate secure HOTP/TOTP Secret Seed
    API-->>Vol: 3. Return TOTP Seed & Session Config
    deactivate API

    %% Offline/Local Generation Phase
    loop Every 10 Seconds (Locally)
        Vol->>Vol: 4. App generates new QR code based on Seed + Time
    end

    %% Scanning Phase
    Student->>Vol: 5. Scans current QR code
    Student->>API: 6. POST /attendance/check-in with scanned token
    activate API
    API->>API: 7. Validate token math (Client Token + Server Secret + Time)
    
    alt Token Valid (Timing matches & Not replayed)
        API->>API: 8. Prevent double-scanning lock
        API-->>Student: 9. 200 OK (Attendance Recorded)
    else Token Invalid (Screenshot or Old QR)
        API-->>Student: 400 Error (Token Expired)
    end
    deactivate API
```

Would you like me to use the `replace_string_in_file` tool to append these diagrams directly into your JUDGE_QNA_ENHANCED.md file, or create a separate architecture markdown file for them?