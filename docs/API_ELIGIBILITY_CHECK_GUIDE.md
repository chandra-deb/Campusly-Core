# API Guide: Check Student Eligibility (Upload Excel/CSV)

This guide documents the new endpoint that allows Presidents and Admins to cross-reference an external list of students (like a quiz result from Google Forms) with our internal attendance records.

## 💡 Why We Need This Feature (Business Case)

In real-world scenarios, activity organizers (Presidents/Admins) often use external platforms like Google Forms, Quizizz, or Kahoot to conduct quizzes or evaluations for an activity. 

**The Problem:** Once the activity is over, the organizer downloads an Excel/CSV file of students who passed the external quiz. However, to issue a certificate or stamp, they *also* need to verify if those students met the internal CAMS attendance requirements (e.g., attended at least 3 out of 4 days). Manually cross-referencing hundreds of rows of Excel data against the CAMS dashboard is incredibly tedious and error-prone.

**The Solution:** This API automates the cross-referencing. The organizer simply uploads their raw Excel/CSV results file directly into CAMS, inputs their minimum score and attendance requirements, and the system instantly calculates and returns a unified list indicating exactly who is eligible.

---

## 🧠 Edge Cases & System Behavior

Because we rely on external data files, the system handles edge cases gracefully:

1. **Duplicate Student IDs in File:** 
   If a student takes the external quiz twice (resulting in two rows with the same Student ID), the system will process the **last row found** in the file (top-to-bottom). 
2. **Student Not in CAMS Database:** 
   We only care about matching the `Student ID`. If the Excel file contains a Student ID that isn't registered in CAMS, the API **will not crash or throw an error**. It will simply output `sessions_attended: 0`. 
3. **Names and Emails:** 
   The `name` and `email` returned in the response are pulled **directly from the uploaded Excel file**, not the internal database. This guarantees the frontend displays exactly what the admin uploaded.

---

## 📌 Endpoint Details

- **URL:** `/api/activities/{activity_id}/check-eligibility`
- **Method:** `POST`
- **Content-Type:** `multipart/form-data`
- **Authentication:** Required (Bearer Token)
- **Authorization:** Must be an Admin or President of the organization that owns the activity.

---

## 📥 Request Parameters

### Path Parameters
| Name | Type | Description |
|------|------|-------------|
| `activity_id` | `integer` | The ID of the activity you are checking attendance for. |

### Query Parameters
| Name | Type | Default | Description |
|------|------|---------|-------------|
| `min_sessions` | `integer` | `3` | The minimum number of **completed** sessions the student must have attended. |
| `min_score` | `float` | `0` | The minimum score required from the uploaded file's "Score" column. |

### Form Data (Body)
| Name | Type | Description |
|------|------|-------------|
| `file` | `File` | The `.xlsx` or `.csv` file. **Must** contain a column named `Student ID`, `ID`, or `student_id`. |

---

## 🚀 Example Usage (JavaScript / Fetch)

Because this endpoint requires uploading a file, you must use `FormData`. **Do not manually set the `Content-Type` header**, the browser will automatically set it to `multipart/form-data` with the correct boundary constraints.

```javascript
async function checkEligibility(activityId, file, minSessions = 3, minScore = 0) {
    const formData = new FormData();
    formData.append('file', file); // The File object from an <input type="file">

    // Build the query string
    const url = `/api/activities/${activityId}/check-eligibility?min_sessions=${minSessions}&min_score=${minScore}`;

    try {
        const response = await fetch(url, {
            method: 'POST',
            headers: {
                // IMPORTANT: Do not set 'Content-Type' here when using FormData
                'Authorization': `Bearer ${localStorage.getItem('token')}`
            },
            body: formData
        });

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.detail || 'Something went wrong');
        }

        const data = await response.json();
        return data; 
        
    } catch (error) {
        console.error("Eligibility check failed:", error);
        alert(error.message); // e.g. "Could not find a 'Student ID' column."
    }
}
```

---

## 📤 Response Schema (200 OK)

A successful request returns a structured JSON object containing summary statistics and a detailed array of results for every student found in the Excel file.

```json
{
  "activity_id": 4,
  "total_checked": 50,
  "total_eligible": 12,
  "min_sessions_required": 3,
  "min_score_required": 10.5,
  "results": [
    {
      "student_id": "202353050002",
      "name": "HUDHAIFA MOHAMMEDNAWWAR QASIM",
      "email": "jarvis86x@gmail.com",
      "score": 11.0,
      "sessions_attended": 3,
      "meets_attendance": true,
      "meets_score": true,
      "is_eligible": true
    },
    {
      "student_id": "202453460071",
      "name": "negla sadia jahan",
      "email": "sadiajahannegla171313@gmail.com",
      "score": 8.0,
      "sessions_attended": 4,
      "meets_attendance": true,
      "meets_score": false,
      "is_eligible": false
    }
  ]
}
```

---

## ❌ Error Responses (400 Bad Request)

The backend has extensive validation to catch weird Excel files. If there is an issue, the response will be a `400 Bad Request` and `response.json().detail` will contain a user-friendly error message you can display directly to the user.

Example `detail` messages your frontend might receive:
- *"The uploaded file is empty."*
- *"The uploaded file contains no data or columns."*
- *"Could not find a 'Student ID' column. Please rename the column containing IDs to 'Student ID'. Columns found: [Timestamp, Email, Score, Name]"*
- *"Excel file must contain a 'Student ID' column."*

### UI/UX Recommendation
Render the result data inside a sortable Data Table, perhaps highlighting rows green/red based on the `is_eligible` boolean value!
