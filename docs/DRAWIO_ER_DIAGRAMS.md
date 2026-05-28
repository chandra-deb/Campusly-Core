# CAMS E-R Diagram Blueprints (Chen's Notation)

This document contains the PlantUML blueprints to automatically generate classic Chen's Notation ER Diagrams (Entities in rectangles, Relationships in diamonds, Attributes in ovals) directly inside your VS Code Draw.io extension.

## 🛠️ How to use this with Mermaid in Draw.io:
1. Create a new file in VS Code: `cams_diagram_1.drawio`
2. At the top menu of Draw.io, go to **Arrange** $\rightarrow$ **Insert** $\rightarrow$ **Advanced** $\rightarrow$ **Mermaid...**
3. Copy one of the code blocks below, paste it into the box, and click **Insert**.
4. Draw.io will instantly generate the diagram. You can then drag the shapes around to make it look perfectly clean!

---

### 1. User & Organization Module
This shows how Users, Students, and Organizations are connected, including the President/Member role bridging.

```mermaid
flowchart TD
    %% Define Chen's Notation Styles
    classDef entity fill:#f9f9f9,stroke:#333,stroke-width:2px;
    classDef attribute fill:#fff,stroke:#333,stroke-width:1px,rx:20,ry:20;
    classDef relationship fill:#f9f9f9,stroke:#333,stroke-width:2px,shape:diamond;

    %% Entities (Rectangles)
    U[USER]:::entity
    S[STUDENT]:::entity
    O[ORGANIZATION]:::entity

    %% Relationships (Diamonds)
    is_a{is_a}:::relationship
    has_role{has_role}:::relationship
    created{created}:::relationship

    %% Attributes for USER
    uid((id)):::attribute
    uemail((email)):::attribute
    uname((name)):::attribute
    utype((user_type)):::attribute

    U --- uid
    U --- uemail
    U --- uname
    U --- utype

    %% Attributes for STUDENT
    sidpk((id)):::attribute
    sid((student_id)):::attribute
    sdept((department)):::attribute
    syear((year)):::attribute

    S --- sidpk
    S --- sid
    S --- sdept
    S --- syear

    %% Attributes for ORGANIZATION
    oid((id)):::attribute
    oname((name)):::attribute
    oactive((is_active)):::attribute

    O --- oid
    O --- oname
    O --- oactive

    %% Attributes for has_role
    rtype((role)):::attribute
    ractive((is_active)):::attribute

    has_role --- rtype
    has_role --- ractive

    %% Connections with Cardinality Labels
    U ---|1| is_a
    is_a ---|0..1| S

    S ---|N| has_role
    has_role ---|M| O

    U ---|1| created
    created ---|N| O
```

---

### 2. Activity & Registration Module
This shows how Students register (and waitlist) for Activities hosted by Organizations.

```mermaid
flowchart TD
    %% Define Chen's Notation Styles
    classDef entity fill:#f9f9f9,stroke:#333,stroke-width:2px;
    classDef attribute fill:#fff,stroke:#333,stroke-width:1px,rx:20,ry:20;
    classDef relationship fill:#f9f9f9,stroke:#333,stroke-width:2px,shape:diamond;

    %% Entities
    S[STUDENT]:::entity
    A[ACTIVITY]:::entity
    O[ORGANIZATION]:::entity

    %% Relationships
    hosts{hosts}:::relationship
    registers{registers}:::relationship
    waitlists{waitlists}:::relationship

    %% Attributes for registers
    rstatus((status)):::attribute
    rcb((cancelled_by)):::attribute
    registers --- rstatus
    registers --- rcb

    %% Attributes for waitlists
    wstatus((status)):::attribute
    wpos((position)):::attribute
    waitlists --- wstatus
    waitlists --- wpos

    %% Attributes for ACTIVITY
    aid((id)):::attribute
    atitle((title)):::attribute
    atype((type)):::attribute
    amax((max_participants)):::attribute

    A --- aid
    A --- atitle
    A --- atype
    A --- amax

    %% Connections
    O ---|1| hosts
    hosts ---|N| A

    S ---|M| registers
    registers ---|N| A

    S ---|M| waitlists
    waitlists ---|N| A
```

---

### 3. Attendance & Sessions Module
This shows the complex multi-day logic: Activities have Sessions, Sessions have Windows, and Students Check-In.

```mermaid
flowchart TD
    %% Define Chen's Notation Styles
    classDef entity fill:#f9f9f9,stroke:#333,stroke-width:2px;
    classDef attribute fill:#fff,stroke:#333,stroke-width:1px,rx:20,ry:20;
    classDef relationship fill:#f9f9f9,stroke:#333,stroke-width:2px,shape:diamond;

    A[ACTIVITY]:::entity
    Sess[ACTIVITY_SESSION]:::entity
    Win[ATTENDANCE_WINDOW]:::entity
    Stu[STUDENT]:::entity

    includes{includes}:::relationship
    has_win{has}:::relationship
    records{records}:::relationship

    %% Attributes for records (attendance check)
    scanat((scanned_at)):::attribute
    devinfo((device_info)):::attribute
    records --- scanat
    records --- devinfo

    %% Attributes for Window
    winid((id)):::attribute
    winnum((window_number)):::attribute
    qr((qr_token)):::attribute
    Win --- winid
    Win --- winnum
    Win --- qr

    %% Attributes for Session
    sessid((id)):::attribute
    sesstitle((title)):::attribute
    sessstat((status)):::attribute
    Sess --- sessid
    Sess --- sesstitle
    Sess --- sessstat

    A ---|1| includes
    includes ---|N| Sess

    Sess ---|1| has_win
    has_win ---|N| Win

    Stu ---|M| records
    records ---|N| Win
```

---

### 4. Rewards (Stamps & Certificates) Module
This shows how Activities generate Stamp Rules and Certificates, and how Students earn them.

```mermaid
flowchart TD
    %% Define Chen's Notation Styles
    classDef entity fill:#f9f9f9,stroke:#333,stroke-width:2px;
    classDef attribute fill:#fff,stroke:#333,stroke-width:1px,rx:20,ry:20;
    classDef relationship fill:#f9f9f9,stroke:#333,stroke-width:2px,shape:diamond;

    Stu[STUDENT]:::entity
    A[ACTIVITY]:::entity
    Rule[STAMP_RULE]:::entity
    Stamp[STAMP]:::entity
    Cert[CERTIFICATE]:::entity

    defines{defines}:::relationship
    produces{produces}:::relationship
    earns{earns}:::relationship
    generates{generates}:::relationship
    receives{receives}:::relationship

    %% Rule attributes
    ruledesc((description)):::attribute
    ruletype((rule_type)):::attribute
    Rule --- ruledesc
    Rule --- ruletype

    %% Stamp attributes
    issuetype((issue_type)):::attribute
    isrevoked((is_revoked)):::attribute
    Stamp --- issuetype
    Stamp --- isrevoked

    %% Cert attributes
    certtype((type)):::attribute
    certurl((pdf_url)):::attribute
    Cert --- certtype
    Cert --- certurl

    A ---|1| defines
    defines ---|N| Rule

    Rule ---|1| produces
    produces ---|N| Stamp

    Stu ---|1| earns
    earns ---|N| Stamp

    A ---|1| generates
    generates ---|N| Cert

    Stu ---|1| receives
    receives ---|N| Cert
```

---

### 5. CAMS Database Design Process (Bonus for Laoshi)
This matches academic lifecycle models (Requirements -> Conceptual -> Logical -> Physical). You can render this directly in markdown or Draw.io.

```mermaid
flowchart LR
    %% Styles
    classDef req fill:#ffe6cc,stroke:#d79b00,stroke-width:2px;
    classDef phase fill:#dae8fc,stroke:#d6b656,stroke-width:2px,font-weight:bold;
    classDef output fill:#d5e8d4,stroke:#82b366,stroke-width:2px,stroke-dasharray: 5 5;

    %% Requirements (External Schemas)
    R1[Req: RBAC & Auth]:::req
    R2[Req: QR Attendance]:::req
    R3[Req: Stamp Rules]:::req

    %% Phases
    CDesign[Conceptual Design\n<small>Chen's Notation</small>]:::phase
    LDesign[Logical Design\n<small>Relational Schema</small>]:::phase
    PDesign[Physical Design\n<small>PostgreSQL / SQLModel</small>]:::phase

    %% Outputs
    CModel[[4 Modular ER Models]]:::output
    LModel[[Crow's Foot ERD\nNormalization]]:::output
    PModel[(Actual Database\nInternal Schema)]:::output

    %% Flow
    R1 --> CDesign
    R2 --> CDesign
    R3 --> CDesign
    
    CDesign --> CModel
    CModel --> LDesign
    
    LDesign --> LModel
    LModel --> PDesign
    
    PDesign --> PModel
```

