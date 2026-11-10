"""Conservative classification of stored university IDs, not identity verification."""
import re

from app.models.enums import AcademicLevel


def infer_academic_level(university_id: str) -> AcademicLevel | None:
    if not isinstance(university_id, str) or not re.fullmatch(r"[0-9]{12}", university_id):
        return None
    if not 1900 <= int(university_id[:4]) <= 2099 or university_id[4] not in "12345789":
        return None
    return {"1": AcademicLevel.PHD, "2": AcademicLevel.MASTER,
            "3": AcademicLevel.BACHELOR}.get(university_id[5])
