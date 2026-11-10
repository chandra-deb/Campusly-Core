"""NUIST degree inference. Unknown formats never receive inferred priority.

Source and scope: docs/architecture/academic-level-prioritization.md.
Student IDs are identifiers, not proof of a student's identity or enrollment.
"""
import re

from app.models.enums import AcademicLevel


def infer_academic_level(student_id: str | None) -> AcademicLevel | None:
    if not student_id or not re.fullmatch(r"[0-9]{12}", student_id):
        return None
    # Reserved category codes 0/6 are deliberately unrecognized.
    if student_id[4] not in "12345789" or not 1900 <= int(student_id[:4]) <= 2099:
        return None
    return {
        "1": AcademicLevel.PHD,
        "2": AcademicLevel.MASTER,
        "3": AcademicLevel.BACHELOR,
    }.get(student_id[5])
