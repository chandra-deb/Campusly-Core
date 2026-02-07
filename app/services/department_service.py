from typing import Dict

from app.exceptions import ValidationError
from app.utils.enum_validation import validate_department, allowed_departments


async def set_student_department(student_id: int, department_value: str) -> Dict[str, str]:
    """Example service function that validates department before persisting.

    This is a lightweight example to show how to use the enum validator.
    In real services, replace the return with DB update logic and return a
    Pydantic response schema as per project conventions.
    """
    # Validate input -- will raise ValidationError with details if invalid
    validate_department(department_value)

    # ... existing DB update logic would go here ...

    # For now return a simple confirmation including allowed list for clients
    return {
        "student_id": str(student_id),
        "department": department_value,
        "note": "Validated and ready for DB update",
    }
