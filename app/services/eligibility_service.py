import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select, func
from sqlalchemy.orm import selectinload
from fastapi import UploadFile
import io
from datetime import datetime, timezone

from app.models.activity import Activity
from app.models.student import Student
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck
from app.services.attendance_service import AttendanceService
from app.exceptions import NotFoundError, ValidationError

class EligibilityService:
    @staticmethod
    async def check_eligibility(
        session: AsyncSession,
        activity_id: int,
        file: UploadFile,
        min_sessions: int,
        min_score: float
    ) -> dict:
        # Load activity along with sessions and windows
        stmt = (
            select(Activity)
            .options(
                selectinload(Activity.sessions)
                .selectinload(ActivitySession.attendance_windows)
            )
            .where(Activity.id == activity_id)
        )
        result = await session.exec(stmt)
        activity = result.first()
        if not activity:
            raise NotFoundError("Activity not found")

        # Create windows mapping
        windows_by_session = {}
        now = datetime.now(timezone.utc)
        for act_session in activity.sessions:
            if act_session.id and AttendanceService.is_session_completion_final(activity, act_session, now):
                windows_by_session[act_session.id] = list(act_session.attendance_windows)

        # Parse file using pandas (supports both CSV and Excel)
        try:
            content = await file.read()
            if not content:
                raise ValidationError("The uploaded file is empty.")

            filename = getattr(file, 'filename', '').lower()
            if filename.endswith('.csv'):
                df = pd.read_csv(io.BytesIO(content))
            else:
                # Default to Excel for .xlsx, .xls
                df = pd.read_excel(io.BytesIO(content))
                
            if df.empty and len(df.columns) == 0:
                raise ValidationError("The uploaded file contains no data or columns.")
                
        except ValidationError:
            raise
        except Exception as e:
            raise ValidationError(f"Could not parse the file. Please ensure it is a valid Excel (.xlsx) or CSV file. Error: {str(e)}")

        # Normalize column names safely
        try:
            df.columns = df.columns.astype(str).str.strip().str.lower()
            
            # Determine column keys with generous matching
            student_id_col = next((col for col in df.columns if 'student id' in col or col == 'id' or col == 'student_id'), None)
            score_col = next((col for col in df.columns if 'score' in col or 'grade' in col or 'points' in col), None)
            name_col = next((col for col in df.columns if 'name' in col or 'full name' in col), None)
            email_col = next((col for col in df.columns if 'email' in col or 'e-mail' in col), None)

            if not student_id_col:
                columns_found = ", ".join(df.columns.tolist())
                raise ValidationError(
                    f"Could not find a 'Student ID' column. "
                    f"Please rename the column containing IDs to 'Student ID'. Columns found: [{columns_found}]"
                )
        except Exception as e:
            if isinstance(e, ValidationError):
                raise
            raise ValidationError(f"Error processing columns in the file: {str(e)}")

        # Extract rows
        try:
            records = df.to_dict('records')
        except Exception as e:
            raise ValidationError(f"Failed to read rows from the file: {str(e)}")
        
        # Get all Student models for the IDs in the file to resolve internal IDs
        student_id_to_record = {}
        target_student_ids = []
        for r in records:
            if pd.isna(r[student_id_col]):
                continue
            std_id_val = str(int(r[student_id_col])) if isinstance(r[student_id_col], float) else str(r[student_id_col]).strip()
            student_id_to_record[std_id_val] = r
            target_student_ids.append(std_id_val)

        if not target_student_ids:
            raise ValidationError("No valid student IDs found in the file.")

        # Query internal student IDs
        student_stmt = select(Student).where(Student.student_id.in_(target_student_ids))
        student_res = await session.exec(student_stmt)
        students = list(student_res.all())
        
        internal_student_id_map = {s.id: s.student_id for s in students if s.id}
        internal_ids = list(internal_student_id_map.keys())

        # If there are internal students, get their attendance checks in one query
        internal_id_to_scanned_windows = {i_id: set() for i_id in internal_ids}
        if internal_ids:
            # We need to know which windows belong to this activity
            all_window_ids = []
            for win_list in windows_by_session.values():
                for w in win_list:
                    if w.id:
                        all_window_ids.append(w.id)
            
            if all_window_ids:
                # Query all checks by these students for these windows
                checks_stmt = select(AttendanceCheck.student_id, AttendanceCheck.window_id).where(
                    AttendanceCheck.student_id.in_(internal_ids),
                    AttendanceCheck.window_id.in_(all_window_ids),
                    AttendanceCheck.is_valid == True
                )
                checks_res = await session.exec(checks_stmt)
                for std_id, win_id in checks_res.all():
                    internal_id_to_scanned_windows[std_id].add(win_id)

        # Build results
        results = []
        total_checked = 0
        total_eligible = 0

        # Create a reverse map so we know internal DB id for a university student_id
        uni_id_to_internal_id = {s.student_id: s.id for s in students}

        for uni_student_id, r in student_id_to_record.items():
            total_checked += 1
            
            # Extract basic info
            raw_score = r[score_col] if score_col and not pd.isna(r[score_col]) else None
            score_val = None
            
            if raw_score is not None:
                # Score can be a string like "11 / 15", safely parse to float if possible
                if isinstance(raw_score, (int, float)):
                    score_val = float(raw_score)
                else:
                    try:
                        score_val = float(str(raw_score).split('/')[0].strip())
                    except (ValueError, TypeError):
                        pass
                
            name_val = str(r[name_col]) if name_col and not pd.isna(r[name_col]) else None
            email_val = str(r[email_col]) if email_col and not pd.isna(r[email_col]) else None

            # Determine attendance
            completed_sessions = 0
            internal_id = uni_id_to_internal_id.get(uni_student_id)
            if internal_id:
                scanned_windows = internal_id_to_scanned_windows.get(internal_id, set())
                # Check each session to see if complete
                for act_session_id in windows_by_session.keys():
                    is_complete = AttendanceService._is_session_complete(
                        session_id=act_session_id,
                        scanned_window_ids=scanned_windows,
                        windows_by_session=windows_by_session
                    )
                    if is_complete:
                        completed_sessions += 1

            meets_attendance = completed_sessions >= min_sessions
            meets_score = True
            if min_score > 0:
                if score_val is not None and score_val >= min_score:
                    meets_score = True
                else:
                    meets_score = False

            is_eligible = meets_attendance and meets_score
            if is_eligible:
                total_eligible += 1

            results.append({
                "student_id": uni_student_id,
                "name": name_val,
                "email": email_val,
                "score": score_val,
                "sessions_attended": completed_sessions,
                "meets_attendance": meets_attendance,
                "meets_score": meets_score,
                "is_eligible": is_eligible
            })

        return {
            "activity_id": activity_id,
            "total_checked": total_checked,
            "total_eligible": total_eligible,
            "min_sessions_required": min_sessions,
            "min_score_required": min_score,
            "results": results
        }
