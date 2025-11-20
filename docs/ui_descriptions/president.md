chandra-deb: Hello....could you please provide me a ui description for president dashboard where he can create activites with all the options?

GitHub Copilot: 

chandra-deb: Hello....could you please provide me a ui description for president dashboard where he can create activites with all the options and do other stuffs?

GitHub Copilot: Searched codebase for "Hello....could you please provide me a ui description for president dashboard where he can create activites with all the options and do other stuffs?", 18 results

I'll provide you with a comprehensive UI description for the President Dashboard. Let me first check your current project structure to better understand what you have so far. 

Read [](file:///home/chandra/Documents/CAMS/.github/copilot-instructions.md)

Searched codebase for "president activity create form routes endpoints", 18 results

Perfect! Now I understand your project completely. Let me provide you with a comprehensive UI description for the President Dashboard. This will be detailed, practical, and aligned with your system's requirements.

---

# 📊 President Dashboard — Comprehensive UI Description

## 🎨 Overview

The President Dashboard is the **control center** for organization presidents to manage all activities, attendance, participants, and certificates for their organization. It's designed to be **clean, functional, and easy to navigate** — no fancy animations, just practical HTML with Tailwind CSS or basic CSS.

---

## 🧭 Dashboard Layout Structure

### **Main Navigation (Sidebar or Top Bar)**
```
┌─────────────────────────────────────────────────┐
│  🏛️ [Organization Name] - President Dashboard   │
├─────────────────────────────────────────────────┤
│  👤 Welcome, [President Name]                    │
│  📧 [Email]                                      │
├─────────────────────────────────────────────────┤
│  📊 Dashboard (Overview)                         │
│  🎯 Activities                                   │
│  📋 Manage Activities                            │
│  ➕ Create New Activity                          │
│  📅 Attendance Management                        │
│  🎫 Certificates & Stamps                        │
│  📈 Reports                                      │
│  👥 Student Participants                         │
│  ⚙️ Settings                                     │
│  🚪 Logout                                       │
└─────────────────────────────────────────────────┘
```

---

## 📊 Section 1: Dashboard Overview (Home)

### **Purpose:**
Give the president a quick snapshot of their organization's activity health.

### **Components:**

#### **Stats Cards (Top Row)**
```
┌──────────────┬──────────────┬──────────────┬──────────────┐
│ 📝 Activities│ ✅ Published │ 👥 Total     │ 📆 Upcoming  │
│              │              │ Participants │              │
│      12      │      8       │     245      │      3       │
│ Total        │ Live         │ This Month   │ This Week    │
└──────────────┴──────────────┴──────────────┴──────────────┘
```

#### **Quick Actions (Center)**
```
┌────────────────────────────────────────────────┐
│  🚀 Quick Actions                               │
├────────────────────────────────────────────────┤
│  [➕ Create New Activity]                       │
│  [📋 View Draft Activities]                     │
│  [📅 Manage Attendance for Today]              │
│  [🎫 Issue Certificates]                        │
└────────────────────────────────────────────────┘
```

#### **Recent Activities Table (Bottom)**
```
┌────────────────────────────────────────────────────────────┐
│  📋 Recent Activities                                       │
├───────────┬─────────┬──────────┬─────────────┬────────────┤
│ Title     │ Status  │ Start    │ Registered  │ Actions    │
├───────────┼─────────┼──────────┼─────────────┼────────────┤
│ Hackathon │ Draft   │ Dec 5    │ 0           │ [Edit]     │
│ Seminar   │ Published│ Nov 20  │ 45          │ [View]     │
└───────────┴─────────┴──────────┴─────────────┴────────────┘
```

---

## ➕ Section 2: Create New Activity (THE MOST IMPORTANT)

This is the **heart of the president's workflow**. The form needs to capture ALL the complex options for activities.

### **Form Layout:**

```
┌──────────────────────────────────────────────────────┐
│  ➕ Create New Activity                               │
├──────────────────────────────────────────────────────┤
│                                                       │
│  📝 BASIC INFORMATION                                 │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  Activity Title *                                     │
│  [_____________________________________________]     │
│                                                       │
│  Description *                                        │
│  [____________________________________________]      │
│  [____________________________________________]      │
│  [____________________________________________]      │
│                                                       │
│  Category *                                           │
│  [▼ Select Category ]                                │
│     Options: Academic, Sports, Cultural, Technical,  │
│              Volunteer, Social, Workshop             │
│                                                       │
│  Activity Type *                                      │
│  ( ) General Activity                                │
│  ( ) Competition                                     │
│  ( ) Volunteer/Service                               │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  📅 DATES & TIMELINE                                  │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  Registration Opens *                                 │
│  [___________] (Date Picker)                         │
│                                                       │
│  Registration Closes *                                │
│  [___________] (Date Picker)                         │
│                                                       │
│  Activity Start Date *                                │
│  [___________] (Date Picker)                         │
│                                                       │
│  Activity End Date *                                  │
│  [___________] (Date Picker)                         │
│                                                       │
│  ☑ Is this a multi-day activity?                     │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  👥 PARTICIPANT CAPACITY                              │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  Maximum Participants                                 │
│  [_____] (Optional, leave blank for unlimited)       │
│                                                       │
│  ☑ Enable Waitlist                                   │
│  Waitlist Max: [_____]                               │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  📋 MULTI-DAY ACTIVITY CONFIGURATION                  │
│  ─────────────────────────────────────────────────   │
│  (Only visible if "multi-day" is checked)            │
│                                                       │
│  Number of Sessions/Days *                            │
│  [___] (e.g., 3 for a 3-day event)                   │
│                                                       │
│  ┌──────────────────────────────────────────────┐   │
│  │ 📆 Session 1                                  │   │
│  ├──────────────────────────────────────────────┤   │
│  │ Date: [___________]                           │   │
│  │ Total Attendance Windows: [___]               │   │
│  │   (How many QR checks for this day?)          │   │
│  └──────────────────────────────────────────────┘   │
│                                                       │
│  ┌──────────────────────────────────────────────┐   │
│  │ 📆 Session 2                                  │   │
│  │ Date: [___________]                           │   │
│  │ Total Attendance Windows: [___]               │   │
│  └──────────────────────────────────────────────┘   │
│                                                       │
│  [+ Add Another Session]                             │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  🏆 STAMP & CERTIFICATE RULES                         │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  ☑ This activity awards stamps                       │
│                                                       │
│  Stamp Rule Type:                                     │
│  ( ) All Days Required                               │
│       → Student must attend ALL sessions             │
│                                                       │
│  ( ) Minimum Days Required                           │
│       → Minimum sessions to attend: [___]            │
│                                                       │
│  ( ) Range-Based (Flexible)                          │
│       → From Session: [___] To Session: [___]        │
│       → Required Attendance: [___] sessions          │
│                                                       │
│  ( ) Per-Day Stamp                                   │
│       → Issue stamp after EACH attended day          │
│                                                       │
│  ( ) Manual Approval (President decides)             │
│                                                       │
│  Stamp Name (Optional):                              │
│  [_____________________________________________]     │
│  (e.g., "Hackathon Participant", "Workshop Complete")│
│                                                       │
│  ☑ Issue Certificate Upon Completion                 │
│                                                       │
│  Certificate Type:                                    │
│  [▼ Select ]                                         │
│     Options: Participation, Winner, Runner-Up,       │
│              Special Recognition, Completion         │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  ⚡ COMPETITION-SPECIFIC OPTIONS                      │
│  ─────────────────────────────────────────────────   │
│  (Only visible if "Competition" type is selected)    │
│                                                       │
│  ☑ Track Competition Results                         │
│                                                       │
│  Number of Winners to Track: [___]                   │
│  (e.g., 3 for 1st, 2nd, 3rd place)                   │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  💬 ADDITIONAL NOTES                                  │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  Internal Notes (Not visible to students)            │
│  [____________________________________________]      │
│  [____________________________________________]      │
│                                                       │
│  ─────────────────────────────────────────────────   │
│                                                       │
│  [💾 Save as Draft]  [📤 Save & Publish]             │
│                                                       │
└──────────────────────────────────────────────────────┘
```

### **Important UX Notes:**

1. **Progressive Disclosure:**
   - Show "Multi-day" fields ONLY if checkbox is checked
   - Show "Competition" fields ONLY if type = Competition
   - Show "Stamp Rules" ONLY if "Awards Stamps" is checked

2. **Validation:**
   - Registration close date must be BEFORE start date
   - End date must be AFTER start date
   - Multi-day sessions must have at least 1 window per day

3. **Draft vs Publish:**
   - **Save as Draft:** President can edit anytime
   - **Publish:** Activity goes live, cannot unpublish (only edit minor details)

---

## 📋 Section 3: Manage Activities

### **Purpose:**
View all activities (draft + published) and manage them.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📋 All Activities                                        │
├──────────────────────────────────────────────────────────┤
│  Filters:                                                 │
│  [All ▼] [Published ▼] [Draft ▼]                        │
│  Search: [_______________] 🔍                            │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎯 Hackathon 2024                                   │ │
│  │ Status: Draft | Type: Competition                   │ │
│  │ Start: Dec 5, 2024 | Registered: 0/50              │ │
│  │                                                      │ │
│  │ [✏️ Edit] [📤 Publish] [🗑️ Delete]                  │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📢 Tech Seminar                                     │ │
│  │ Status: Published | Type: General                   │ │
│  │ Start: Nov 20, 2024 | Registered: 45/100           │ │
│  │                                                      │ │
│  │ [👁️ View Details] [📅 Manage Attendance]           │ │
│  │ [🎫 Issue Certificates]                             │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📅 Section 4: Attendance Management

### **Purpose:**
Manage attendance windows, generate QR codes, view who attended.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📅 Attendance Management: [Activity Name]                │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Sessions:                                                │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📆 Session 1 — Nov 20, 2024                         │ │
│  │ Total Windows: 3                                    │ │
│  │                                                      │ │
│  │ Attendance Windows:                                 │ │
│  │                                                      │ │
│  │ ┌──────────────────────────────────────────────┐   │ │
│  │ │ Window 1: 9:00 AM - 9:30 AM                   │   │ │
│  │ │ Status: Closed                                │   │ │
│  │ │ Attended: 42/45                               │   │ │
│  │ │ [👁️ View List] [📊 Export]                    │   │ │
│  │ └──────────────────────────────────────────────┘   │ │
│  │                                                      │ │
│  │ ┌──────────────────────────────────────────────┐   │ │
│  │ │ Window 2: 11:00 AM - 11:30 AM                 │   │ │
│  │ │ Status: Active                                │   │ │
│  │ │ 🟢 QR Code Active                             │   │ │
│  │ │ [🔄 Refresh QR] [📥 Download QR]              │   │ │
│  │ │                                                │   │ │
│  │ │ [QR Code Image Display]                       │   │ │
│  │ │                                                │   │ │
│  │ │ Attended: 38/45 (Live Count)                  │   │ │
│  │ └──────────────────────────────────────────────┘   │ │
│  │                                                      │ │
│  │ [➕ Create New Window]                              │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

### **Create New Attendance Window Modal:**

```
┌──────────────────────────────────────────────┐
│  ➕ Create Attendance Window                  │
├──────────────────────────────────────────────┤
│                                               │
│  Session: [▼ Select Session]                 │
│                                               │
│  Opens At:                                    │
│  [Date] [Time]                               │
│                                               │
│  Closes At:                                   │
│  [Date] [Time]                               │
│                                               │
│  [✅ Create Window] [❌ Cancel]               │
│                                               │
└──────────────────────────────────────────────┘
```

---

## 🎫 Section 5: Certificates & Stamps

### **Purpose:**
Issue certificates manually, view who earned stamps, track completion.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  🎫 Certificates & Stamps                                 │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Select Activity: [▼ Hackathon 2024]                     │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📊 Stamp Progress Summary                                │
│                                                           │
│  Total Registered: 45                                     │
│  Stamps Earned: 38                                        │
│  Pending: 7 (incomplete attendance)                       │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  👥 Participants:                                         │
│                                                           │
│  ┌─────────┬──────────┬────────────┬─────────────────┐  │
│  │ Student │ Attended │ Stamp      │ Certificate     │  │
│  │ Name    │ Sessions │ Status     │ Status          │  │
│  ├─────────┼──────────┼────────────┼─────────────────┤  │
│  │ John    │ 3/3      │ ✅ Earned  │ ❌ Not Issued   │  │
│  │         │          │            │ [📄 Issue Cert] │  │
│  ├─────────┼──────────┼────────────┼─────────────────┤  │
│  │ Sarah   │ 2/3      │ ⏳ Pending │ —               │  │
│  ├─────────┼──────────┼────────────┼─────────────────┤  │
│  │ Mike    │ 3/3      │ ✅ Earned  │ ✅ Issued       │  │
│  └─────────┴──────────┴────────────┴─────────────────┘  │
│                                                           │
│  [🎫 Bulk Issue Certificates]                            │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

### **Issue Certificate Modal:**

```
┌──────────────────────────────────────────────┐
│  📄 Issue Certificate                         │
├──────────────────────────────────────────────┤
│                                               │
│  Student: John Doe                           │
│  Activity: Hackathon 2024                    │
│                                               │
│  Certificate Type:                            │
│  ( ) Participation                           │
│  ( ) Winner (1st Place)                      │
│  ( ) Runner Up (2nd Place)                   │
│  ( ) Special Recognition                     │
│                                               │
│  Optional Message:                            │
│  [_____________________________________]     │
│                                               │
│  [✅ Issue Certificate] [❌ Cancel]           │
│                                               │
└──────────────────────────────────────────────┘
```

---

## 👥 Section 6: Student Participants View

### **Purpose:**
See all registered students, manage waitlist, export lists.

```
┌──────────────────────────────────────────────────────────┐
│  👥 Participants: [Activity Name]                         │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Tabs: [Registered] [Waitlist] [Withdrawn]              │
│                                                           │
│  ┌─────────┬────────────┬──────────────┬──────────────┐ │
│  │ Student │ Department │ Registered   │ Actions      │ │
│  │ ID      │            │ On           │              │ │
│  ├─────────┼────────────┼──────────────┼──────────────┤ │
│  │ S12345  │ CS         │ Nov 10, 2024 │ [👁️ View]    │ │
│  │ John    │            │              │ [❌ Remove]  │ │
│  └─────────┴────────────┴──────────────┴──────────────┘ │
│                                                           │
│  [📥 Export to CSV] [📧 Send Email to All]               │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📈 Section 7: Reports & Analytics

### **Purpose:**
See analytics about activities, participants, attendance rates.

```
┌──────────────────────────────────────────────────────────┐
│  📈 Reports & Analytics                                   │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  📊 Organization Performance                              │
│                                                           │
│  Total Activities This Year: 12                           │
│  Total Participants: 450                                  │
│  Average Attendance Rate: 85%                             │
│  Stamps Issued: 320                                       │
│  Certificates Issued: 280                                 │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📅 Activity-Wise Breakdown                               │
│                                                           │
│  [Table with activity performance metrics]               │
│                                                           │
│  [📥 Export Full Report (PDF)]                           │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 🎨 Design Guidelines

### **Visual Style:**
- **Clean & Professional:** White/light gray background
- **Color Coding:**
  - 🟢 Green: Active, Published, Success
  - 🟡 Yellow: Draft, Pending
  - 🔴 Red: Closed, Error
  - 🔵 Blue: Links, Actions

### **Typography:**
- Headers: Bold, 18-24px
- Body: Regular, 14-16px
- Use system fonts (Arial, Helvetica, sans-serif) or Tailwind defaults

### **Responsiveness:**
- Mobile-friendly layout
- Tables collapse into cards on small screens
- Forms stack vertically on mobile

---

## 🛠️ Technical Implementation Notes

### **Frontend Stack:**
- **HTML + Jinja2 Templates**
- **Tailwind CSS or Basic CSS**
- **Minimal JavaScript** (only for:
  - Dynamic form fields (add/remove sessions)
  - Date pickers
  - Modal pop-ups
  - Live QR refresh)

### **Backend Endpoints Needed:**
- `GET /president/dashboard` — Dashboard data
- `POST /president/activities` — Create activity
- `GET /president/activities` — List activities
- `PUT /president/activities/{id}` — Edit activity
- `POST /president/activities/{id}/publish` — Publish
- `POST /president/activities/{id}/sessions` — Create session
- `POST /president/sessions/{id}/windows` — Create attendance window
- `GET /president/activities/{id}/attendance` — Attendance data
- `POST /president/certificates/issue` — Issue certificate
- `GET /president/participants/{activity_id}` — Participant list

---

## 🚀 Next Steps for Implementation

1. **Start with the Dashboard Overview** (simplest page)
2. **Build the Create Activity Form** (most complex, but core feature)
3. **Add Activity Management** (list, edit, delete)
4. **Implement Attendance Management** (with QR generation)
5. **Build Certificate Issuance System**
6. **Add Reports & Analytics**

---

## 💡 Learning Takeaways

From building this President Dashboard, you'll learn:

✅ **Complex form design** (multi-step, conditional fields)  
✅ **State management** (draft vs published)  
✅ **Real-time data updates** (attendance counts)  
✅ **Role-based UI** (president-specific views)  
✅ **Data export patterns** (CSV, PDF)  
✅ **QR code generation & display**  
✅ **Practical HTML/CSS layout skills**  

---

Does this description help you visualize the President Dashboard? I can help you:
1. **Create the actual HTML templates** for any section
2. **Design the backend API endpoints** to power these views
3. **Build the form validation logic**
4. **Implement the QR code generation**

Which part would you like to tackle first? 🚀

chandra-deb: could you please provide me a ui description for student dashboard where he do his/her stuffs?

GitHub Copilot: Absolutely! Let me provide you with a comprehensive UI description for the **Student Dashboard**. This will be the primary interface where students interact with activities, track their participation, and manage their academic engagement.

---

# 🎓 Student Dashboard — Comprehensive UI Description

## 🎨 Overview

The Student Dashboard is designed to be **simple, intuitive, and student-friendly**. Students should be able to:
- Discover upcoming activities
- Register/withdraw easily
- Track their attendance progress
- View earned stamps & certificates
- Scan QR codes for attendance

The UI should feel **welcoming and motivating** — showing students their achievements and encouraging participation.

---

## 🧭 Dashboard Layout Structure

### **Main Navigation (Top Bar or Sidebar)**
```
┌─────────────────────────────────────────────────┐
│  🎓 Campus Activity Management System            │
├─────────────────────────────────────────────────┤
│  👤 Welcome, [Student Name]                      │
│  🆔 Student ID: [S12345]                         │
│  📧 [Email]                                      │
├─────────────────────────────────────────────────┤
│  🏠 Dashboard (Home)                             │
│  🎯 Browse Activities                            │
│  📋 My Registrations                             │
│  📅 My Attendance                                │
│  🏆 My Stamps & Certificates                     │
│  📊 My Profile                                   │
│  🚪 Logout                                       │
└─────────────────────────────────────────────────┘
```

---

## 🏠 Section 1: Dashboard Home (Overview)

### **Purpose:**
Give students a quick snapshot of their activity engagement and upcoming events.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  🏠 Dashboard — Welcome, [Student Name]!                  │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  📊 My Activity Stats                                     │
│  ┌──────────────┬──────────────┬──────────────┬────────┐│
│  │ 📝 Registered│ ✅ Completed │ 🏆 Stamps    │ 🎫 Certs││
│  │              │              │              │         ││
│  │      8       │      5       │     12       │    4    ││
│  │ Activities   │ Activities   │ Earned       │ Earned  ││
│  └──────────────┴──────────────┴──────────────┴────────┘│
│                                                           │
│  ⚠️ Alerts & Reminders                                    │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🔔 Registration for "Tech Workshop" closes in 2 days││
│  │ 🔔 "Hackathon 2024" Session 2 starts tomorrow      ││
│  │ 🔔 Scan QR for "Seminar Series" — Session 1 active ││
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  🎯 Upcoming Activities (Next 7 Days)                     │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📅 Nov 18, 2025 — Tech Workshop                    │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │ Status: ✅ Registered | Session 1 of 3             │ │
│  │ [👁️ View Details] [📍 View Location]              │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📅 Nov 20, 2025 — Cultural Night                   │ │
│  │ 🏛️ Arts & Culture Society                          │ │
│  │ Status: 🔴 Not Registered | Registration Open      │ │
│  │ [➕ Register Now]                                   │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  🔥 Trending Activities (Most Popular)                    │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🔥 Hackathon 2024 — 150 students registered        │ │
│  │ 🔥 Sports Fest — 120 students registered           │ │
│  │ 🔥 AI Workshop — 95 students registered            │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 🎯 Section 2: Browse Activities (Discovery)

### **Purpose:**
Students discover and explore all available published activities.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  🎯 Browse All Activities                                 │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  🔍 Search & Filter                                       │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Search: [_______________________] 🔍                    │
│                                                           │
│  Filters:                                                 │
│  Category: [All ▼] [Academic ▼] [Sports ▼] [Cultural ▼] │
│  Type: [All ▼] [General ▼] [Competition ▼] [Volunteer ▼]│
│  Status: [All ▼] [Open for Registration ▼] [Upcoming ▼] │
│  Date Range: [From: _____] [To: _____]                   │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📋 Activities                                            │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎯 Hackathon 2024                                   │ │
│  │ 🏛️ Computer Science Club | 🏆 Competition          │ │
│  │                                                      │ │
│  │ 📅 Dec 5-7, 2025 (3 days)                          │ │
│  │ 📍 Tech Hub Building                                │ │
│  │ 👥 145/150 registered | ⏰ Registration closes Dec 1│ │
│  │                                                      │ │
│  │ 📝 Brief description of the hackathon event...      │ │
│  │                                                      │ │
│  │ 🏆 Awards Stamp: ✅ | Certificate: ✅               │ │
│  │                                                      │ │
│  │ [👁️ View Full Details] [➕ Register Now]           │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📢 Tech Seminar Series                              │ │
│  │ 🏛️ Engineering Society | 📚 General                │ │
│  │                                                      │ │
│  │ 📅 Nov 20, 22, 25, 2025 (4 sessions)               │ │
│  │ 📍 Lecture Hall A                                   │ │
│  │ 👥 85/100 registered | ⏰ Registration closes Nov 18│ │
│  │                                                      │ │
│  │ 📝 Learn about cutting-edge technologies...         │ │
│  │                                                      │ │
│  │ 🏆 Awards Stamp: ✅ (Attend 3/4 sessions)           │ │
│  │                                                      │ │
│  │ [👁️ View Full Details] [➕ Register Now]           │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎨 Cultural Night                                   │ │
│  │ 🏛️ Arts Society | 🎭 Cultural                      │ │
│  │                                                      │ │
│  │ 📅 Nov 20, 2025 (Single Day)                       │ │
│  │ 📍 University Auditorium                            │ │
│  │ 👥 200/250 registered | ⏰ Registration closes Nov 17│ │
│  │                                                      │ │
│  │ Status: ✅ You are registered                       │ │
│  │                                                      │ │
│  │ [👁️ View Details] [❌ Withdraw]                    │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  [Load More...]                                          │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📋 Section 3: Activity Details Page

### **Purpose:**
Show complete information about a specific activity before registration.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  ← Back to Browse                                         │
│                                                           │
│  🎯 Hackathon 2024                                        │
│  🏛️ Computer Science Club                                │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  📊 Quick Info                                            │
│  ┌──────────────┬──────────────┬──────────────┬────────┐│
│  │ 🗓️ Duration  │ 📍 Location  │ 👥 Capacity  │ 🏆 Type││
│  │              │              │              │         ││
│  │ Dec 5-7      │ Tech Hub     │ 145/150      │ Comp   ││
│  │ 3 Days       │ Building     │              │        ││
│  └──────────────┴──────────────┴──────────────┴────────┘│
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📝 Description                                           │
│                                                           │
│  Join us for the annual university hackathon! Build      │
│  innovative solutions, collaborate with peers, and win   │
│  exciting prizes. This is a 3-day intensive coding       │
│  event with workshops, mentorship, and competitions.     │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📅 Schedule                                              │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Day 1 — Dec 5, 2025                                 │ │
│  │ 🕐 9:00 AM - 6:00 PM                                │ │
│  │ ✅ Opening Ceremony & Team Formation                │ │
│  │ 📍 Attendance Required (2 QR checks)                │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Day 2 — Dec 6, 2025                                 │ │
│  │ 🕐 9:00 AM - 9:00 PM                                │ │
│  │ ✅ Coding & Development                             │ │
│  │ 📍 Attendance Required (3 QR checks)                │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Day 3 — Dec 7, 2025                                 │ │
│  │ 🕐 9:00 AM - 4:00 PM                                │ │
│  │ ✅ Final Presentations & Judging                    │ │
│  │ 📍 Attendance Required (2 QR checks)                │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  🏆 Rewards & Recognition                                 │
│                                                           │
│  ✅ Stamp: Yes — Awarded after attending all 3 days      │
│  ✅ Certificate: Yes — Participation certificate         │
│  🏆 Competition Prizes: 1st, 2nd, 3rd place              │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  ⚠️ Requirements                                          │
│                                                           │
│  • Must attend ALL 3 days to earn stamp                  │
│  • Minimum 80% QR attendance per day required            │
│  • Registration closes: Dec 1, 2025                      │
│  • Cannot withdraw after Nov 30, 2025                    │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📞 Contact Information                                   │
│                                                           │
│  Organizer: Computer Science Club                        │
│  President: John Doe                                     │
│  Email: csclub@university.edu                            │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Status: 🔴 Not Registered                               │
│                                                           │
│  [➕ Register for This Activity]                         │
│                                                           │
│  Or:                                                      │
│                                                           │
│  Status: ✅ You are registered                           │
│  Registered on: Nov 10, 2025                             │
│                                                           │
│  [❌ Withdraw from Activity]                             │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📋 Section 4: My Registrations

### **Purpose:**
Show all activities the student is registered for (upcoming, ongoing, completed).

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📋 My Registrations                                      │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Tabs: [Upcoming] [In Progress] [Completed] [Withdrawn] │
│                                                           │
│  ─────────────────────────────────────────────────       │
│  🎯 UPCOMING TAB                                          │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎯 Hackathon 2024                                   │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │                                                      │ │
│  │ 📅 Starts: Dec 5, 2025 (20 days left)              │ │
│  │ 📍 Tech Hub Building                                │ │
│  │                                                      │ │
│  │ Status: ⏰ Upcoming                                  │ │
│  │ Registration: ✅ Confirmed                           │ │
│  │                                                      │ │
│  │ [👁️ View Details] [📅 Add to Calendar]             │ │
│  │ [❌ Withdraw] (Available until Nov 30)             │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📢 Tech Seminar Series                              │ │
│  │ 🏛️ Engineering Society                             │ │
│  │                                                      │ │
│  │ 📅 Starts: Nov 18, 2025 (3 days left)              │ │
│  │ 📍 Lecture Hall A                                   │ │
│  │                                                      │ │
│  │ Status: ⏰ Starting Soon                             │ │
│  │ ⚠️ Registration closes tomorrow!                    │ │
│  │                                                      │ │
│  │ [👁️ View Details] [❌ Withdraw]                    │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ─────────────────────────────────────────────────       │
│  📍 IN PROGRESS TAB                                       │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎨 Cultural Week                                    │ │
│  │ 🏛️ Arts Society                                     │ │
│  │                                                      │ │
│  │ 📅 Nov 15-18, 2025 (Day 1 of 4 — Active)           │ │
│  │ 📍 University Auditorium                            │ │
│  │                                                      │ │
│  │ 📊 Your Progress:                                   │ │
│  │ ┌────────────────────────────────────────────┐     │ │
│  │ │ ▓▓▓▓▓░░░░░░░ 40% Complete                  │     │ │
│  │ └────────────────────────────────────────────┘     │ │
│  │                                                      │ │
│  │ Sessions Attended: 0/4                              │ │
│  │                                                      │ │
│  │ 🔔 Next Session: TODAY at 2:00 PM                  │ │
│  │ 📱 QR Check-in Available Now!                       │ │
│  │                                                      │ │
│  │ [📱 Scan QR Code] [👁️ View Attendance]             │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ─────────────────────────────────────────────────       │
│  ✅ COMPLETED TAB                                         │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 💻 Python Workshop                                  │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │                                                      │ │
│  │ 📅 Oct 20-22, 2025 (Completed)                     │ │
│  │                                                      │ │
│  │ 📊 Final Result:                                    │ │
│  │ ✅ Attended: 3/3 sessions (100%)                    │ │
│  │ ✅ Stamp Earned: "Python Workshop Completion"       │ │
│  │ ✅ Certificate Issued                                │ │
│  │                                                      │ │
│  │ [👁️ View Details] [📄 View Certificate]            │ │
│  │ [🏆 View Stamp]                                     │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📅 Section 5: My Attendance (Detailed Progress Tracking)

### **Purpose:**
Students track their attendance progress for multi-day activities.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📅 My Attendance                                         │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Select Activity: [▼ Cultural Week]                      │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  🎨 Cultural Week — Attendance Tracker                    │
│  🏛️ Arts Society                                         │
│                                                           │
│  Overall Progress:                                        │
│  ┌─────────────────────────────────────────────────┐    │
│  │ ▓▓▓▓▓▓▓░░░░░ 60% Sessions Attended (3/5)        │    │
│  └─────────────────────────────────────────────────┘    │
│                                                           │
│  Stamp Status: ⏳ In Progress (Need 4/5 sessions)        │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📆 Session Details                                       │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Session 1 — Nov 15, 2025                            │ │
│  │ Status: ✅ COMPLETED                                 │ │
│  │                                                      │ │
│  │ QR Check-ins:                                       │ │
│  │ ✅ Window 1: 9:05 AM (Checked In)                   │ │
│  │ ✅ Window 2: 11:20 AM (Checked In)                  │ │
│  │ ✅ Window 3: 2:15 PM (Checked In)                   │ │
│  │                                                      │ │
│  │ Result: 3/3 windows attended (100%)                 │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Session 2 — Nov 16, 2025                            │ │
│  │ Status: ⚠️ INCOMPLETE                                │ │
│  │                                                      │ │
│  │ QR Check-ins:                                       │ │
│  │ ✅ Window 1: 9:10 AM (Checked In)                   │ │
│  │ ❌ Window 2: — (Missed)                             │ │
│  │ ✅ Window 3: 2:30 PM (Checked In)                   │ │
│  │                                                      │ │
│  │ Result: 2/3 windows attended (67%)                  │ │
│  │ ⚠️ Did not meet 80% requirement for this session    │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Session 3 — Nov 17, 2025 (TODAY)                   │ │
│  │ Status: 🟢 ACTIVE                                   │ │
│  │                                                      │ │
│  │ QR Check-ins:                                       │ │
│  │ ✅ Window 1: 9:08 AM (Checked In)                   │ │
│  │ 🟢 Window 2: 12:00 PM - 12:30 PM (Active Now!)     │ │
│  │    [📱 Scan QR Code Now]                            │ │
│  │ ⏰ Window 3: 3:00 PM - 3:30 PM (Upcoming)           │ │
│  │                                                      │ │
│  │ Result: 1/3 windows attended so far                 │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ Session 4 — Nov 18, 2025                            │ │
│  │ Status: ⏰ UPCOMING                                  │ │
│  │                                                      │ │
│  │ Scheduled Windows:                                  │ │
│  │ ⏰ Window 1: 9:00 AM - 9:30 AM                      │ │
│  │ ⏰ Window 2: 12:00 PM - 12:30 PM                    │ │
│  │ ⏰ Window 3: 3:00 PM - 3:30 PM                      │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📱 Section 6: QR Code Scanner (Attendance Check-In)

### **Purpose:**
Dedicated page/modal for students to scan QR codes for attendance.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📱 Scan QR Code for Attendance                           │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Select Activity:                                         │
│  [▼ Cultural Week — Session 3]                           │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  🎨 Cultural Week                                         │
│  Session 3 — Nov 17, 2025                                │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📷 Camera View (QR Scanner)                              │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │                                                      │ │
│  │              [Camera Feed Here]                     │ │
│  │                                                      │ │
│  │           Point camera at QR code                   │ │
│  │                                                      │ │
│  │              ┌─────────────┐                        │ │
│  │              │  QR Target  │                        │ │
│  │              │   Area      │                        │ │
│  │              └─────────────┘                        │ │
│  │                                                      │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  Status: 🔍 Scanning...                                  │
│                                                           │
│  Or enter code manually:                                 │
│  [_______________________________________]               │
│  [✅ Submit Code]                                        │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  💡 Tips:                                                 │
│  • Make sure QR code is within the frame                 │
│  • Ensure good lighting                                  │
│  • Hold phone steady                                     │
│  • Check-in window: 12:00 PM - 12:30 PM                 │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

### **After Successful Scan:**

```
┌──────────────────────────────────────────────────────────┐
│  ✅ Attendance Recorded Successfully!                     │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  🎨 Cultural Week — Session 3                            │
│                                                           │
│  ✅ Check-in Time: 12:15 PM                              │
│  ✅ Window: 2 of 3                                       │
│                                                           │
│  📊 Your Progress:                                        │
│  • Today: 2/3 windows checked (67%)                      │
│  • Overall: 4/12 windows across all sessions             │
│                                                           │
│  🏆 Status Update:                                        │
│  ⏳ Stamp Progress: 60% complete (3/5 sessions)          │
│                                                           │
│  ⏰ Next Check-in Window:                                 │
│  Window 3 — Today at 3:00 PM - 3:30 PM                   │
│                                                           │
│  [🏠 Back to Dashboard] [📅 View Full Attendance]       │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

### **Error State (Invalid QR):**

```
┌──────────────────────────────────────────────────────────┐
│  ❌ Attendance Check-in Failed                            │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  ⚠️ Error: Invalid QR Code                               │
│                                                           │
│  Possible reasons:                                        │
│  • QR code has expired                                   │
│  • Wrong activity or session                             │
│  • Check-in window is closed                             │
│  • You are not registered for this activity              │
│  • You already checked in for this window                │
│                                                           │
│  Please contact the event organizer if you think this    │
│  is an error.                                             │
│                                                           │
│  [🔄 Try Again] [🏠 Back to Dashboard]                   │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 🏆 Section 7: My Stamps & Certificates

### **Purpose:**
Display all earned stamps and certificates (student's achievements).

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  🏆 My Stamps & Certificates                              │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  Tabs: [🏆 Stamps] [🎫 Certificates]                     │
│                                                           │
│  ─────────────────────────────────────────────────       │
│  🏆 STAMPS TAB                                            │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Total Stamps Earned: 12                                 │
│  Stamps This Semester: 8                                 │
│                                                           │
│  Filter: [All ▼] [This Semester ▼] [Last Semester ▼]    │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎖️ Python Workshop Completion                       │ │
│  │                                                      │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │ 📅 Earned: Oct 22, 2025                             │ │
│  │                                                      │ │
│  │ Activity: Python Workshop (3 days)                  │ │
│  │ Requirement: Attended all 3 sessions                │ │
│  │ Status: ✅ Verified                                  │ │
│  │                                                      │ │
│  │ [👁️ View Activity Details]                          │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎖️ Seminar Series Attendee                          │ │
│  │                                                      │ │
│  │ 🏛️ Engineering Society                             │ │
│  │ 📅 Earned: Nov 5, 2025                              │ │
│  │                                                      │ │
│  │ Activity: Tech Seminar Series (4 sessions)          │ │
│  │ Requirement: Attended at least 3/4 sessions         │ │
│  │ Status: ✅ Verified                                  │ │
│  │                                                      │ │
│  │ [👁️ View Activity Details]                          │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🎖️ Hackathon Participant 2024                       │ │
│  │                                                      │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │ 📅 Earned: Dec 7, 2025 (Upcoming)                   │ │
│  │                                                      │ │
│  │ Activity: Hackathon 2024 (3 days)                   │ │
│  │ Status: ⏳ In Progress (0/3 days completed)          │ │
│  │                                                      │ │
│  │ [📅 View Attendance Progress]                       │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ─────────────────────────────────────────────────       │
│  🎫 CERTIFICATES TAB                                      │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Total Certificates Earned: 4                            │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 📜 Certificate of Participation                     │ │
│  │                                                      │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │ Activity: Python Workshop                           │ │
│  │                                                      │ │
│  │ 📅 Issued: Oct 22, 2025                             │ │
│  │ 🔢 Verification Code: PW-2025-12345                 │ │
│  │                                                      │ │
│  │ [📄 View Certificate] [📥 Download PDF]             │ │
│  │ [🔗 Share Verification Link]                        │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
│  ┌────────────────────────────────────────────────────┐ │
│  │ 🏆 1st Place Winner                                 │ │
│  │                                                      │ │
│  │ 🏛️ Computer Science Club                           │ │
│  │ Activity: Coding Competition Fall 2025              │ │
│  │                                                      │ │
│  │ 📅 Issued: Oct 15, 2025                             │ │
│  │ 🔢 Verification Code: CC-2025-WINNER-001            │ │
│  │                                                      │ │
│  │ [📄 View Certificate] [📥 Download PDF]             │ │
│  │ [🔗 Share on LinkedIn]                              │ │
│  └────────────────────────────────────────────────────┘ │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 📊 Section 8: My Profile

### **Purpose:**
Student can view and edit their profile information.

### **Layout:**

```
┌──────────────────────────────────────────────────────────┐
│  📊 My Profile                                            │
├──────────────────────────────────────────────────────────┤
│                                                           │
│  👤 Personal Information                                  │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Profile Photo:                                           │
│  [Profile Picture]                                        │
│  [📷 Change Photo]                                        │
│                                                           │
│  Full Name:                                               │
│  [John Michael Doe_________________]                     │
│                                                           │
│  Student ID:                                              │
│  [S12345] (Cannot be changed)                            │
│                                                           │
│  Email:                                                   │
│  [john.doe@university.edu__________] (Cannot be changed) │
│                                                           │
│  Phone Number:                                            │
│  [+1 234-567-8900__________________]                     │
│                                                           │
│  Department:                                              │
│  [▼ Computer Science]                                    │
│                                                           │
│  Year:                                                    │
│  [▼ 3rd Year]                                            │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  📊 Activity Statistics                                   │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  Member Since: August 2023                               │
│  Total Activities Joined: 15                             │
│  Activities Completed: 12                                │
│  Completion Rate: 80%                                    │
│  Stamps Earned: 12                                       │
│  Certificates Earned: 4                                  │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  🔔 Notification Preferences                              │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  ☑ Email notifications for activity reminders            │
│  ☑ Email notifications for new activities                │
│  ☑ Push notifications for attendance windows             │
│  ☐ Weekly activity digest                                │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  🔒 Security                                              │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  [🔑 Change Password]                                    │
│                                                           │
│  ─────────────────────────────────────────────────       │
│                                                           │
│  [💾 Save Changes] [❌ Cancel]                           │
│                                                           │
└──────────────────────────────────────────────────────────┘
```

---

## 🎨 Design Guidelines for Student Dashboard

### **Visual Style:**
- **Friendly & Welcoming:** Use bright, positive colors
- **Clear Visual Hierarchy:** Important actions stand out
- **Mobile-First:** Students will primarily use phones
- **Card-Based Layout:** Each activity/item is a card
- **Progress Indicators:** Visual bars, percentages, checkmarks

### **Color Scheme:**
- 🟢 **Green:** Completed, Success, Active
- 🟡 **Yellow:** Warning, Upcoming, In Progress
- 🔴 **Red:** Missed, Error, Urgent
- 🔵 **Blue:** Links, Information, Primary Actions
- ⚪ **Gray:** Disabled, Past events

### **Mobile Responsiveness:**
- Stack cards vertically on mobile
- Large touch targets (buttons, links)
- Collapsible sections
- Bottom navigation for easy thumb access
- QR scanner optimized for mobile camera

### **Accessibility:**
- High contrast text
- Clear labels
- Screen reader friendly
- Keyboard navigation support
- Alternative text for images

---

## 📱 Mobile-Specific Features

### **Bottom Navigation Bar (Mobile):**
```
┌────────┬────────┬────────┬────────┬────────┐
│   🏠   │   🎯   │   📱   │   🏆   │   👤   │
│  Home  │Browse  │  QR    │Stamps  │Profile │
└────────┴────────┴────────┴────────┴────────┘
```

The QR Scanner should be easily accessible from the bottom nav for quick attendance check-ins.

---

## 🔔 Notification System

### **Types of Notifications:**
1. **Registration Reminders:** "Registration for 'Hackathon 2024' closes in 2 days"
2. **Attendance Alerts:** "QR check-in for 'Cultural Week' is now active!"
3. **Achievement Notifications:** "🎉 You earned a new stamp: Python Workshop Completion"
4. **Certificate Issued:** "Your certificate for 'Tech Seminar' is ready to download"
5. **Upcoming Events:** "Reminder: 'Hackathon 2024' starts tomorrow"

---

## 🛠️ Technical Implementation Notes

### **Frontend Stack:**
- **HTML + Jinja2 Templates**
- **Tailwind CSS or Bootstrap**
- **Minimal JavaScript:**
  - QR Scanner (use library like `html5-qrcode`)
  - Live countdown timers
  - Modal dialogs
  - Form validation
  - Real-time attendance updates

### **Key Backend Endpoints Needed:**

```
GET  /student/dashboard           — Dashboard stats & alerts
GET  /student/activities           — Browse all activities
GET  /student/activities/{id}      — Activity details
POST /student/activities/{id}/register  — Register
POST /student/activities/{id}/withdraw  — Withdraw
GET  /student/registrations        — My registrations
GET  /student/attendance/{id}      — Attendance tracker
POST /student/attendance/scan      — QR code submission
GET  /student/stamps               — My stamps
GET  /student/certificates         — My certificates
GET  /student/profile              — Profile data
PUT  /student/profile              — Update profile
```

---

## 🚀 Implementation Priority

### **Phase 1 (MVP):**
1. ✅ Dashboard Home (overview)
2. ✅ Browse Activities
3. ✅ Activity Details + Register
4. ✅ My Registrations

### **Phase 2:**
5. ✅ QR Scanner (attendance)
6. ✅ My Attendance (progress tracker)

### **Phase 3:**
7. ✅ My Stamps & Certificates
8. ✅ Profile Management
9. ✅ Notifications

---

## 💡 Learning Takeaways

Building this Student Dashboard will teach you:

✅ **User-centric design** (thinking from student perspective)  
✅ **Mobile-first development** (responsive layouts)  
✅ **Real-time features** (QR scanning, live updates)  
✅ **Progress tracking UI** (visual indicators, percentages)  
✅ **Notification systems** (alerts, reminders)  
✅ **State management** (registered vs not, completed vs in-progress)  
✅ **Camera integration** (QR code scanning)  
✅ **Achievement displays** (gamification elements)  

---

## 🎯 Key UX Principles for Student Dashboard

1. **Clarity:** Students should immediately understand what they need to do
2. **Motivation:** Show achievements prominently to encourage participation
3. **Simplicity:** Don't overwhelm with options
4. **Feedback:** Always confirm actions (registered, checked in, etc.)
5. **Accessibility:** Easy to use on any device, any time

---

Does this comprehensive student dashboard description help you visualize the student experience? Would you like me to:

1. **Create the actual HTML templates** for specific sections?
2. **Build the QR scanner page** with JavaScript?
3. **Design the backend API endpoints** to power these views?
4. **Create the database queries** for attendance tracking?

Let me know which part you'd like to build first! 🚀