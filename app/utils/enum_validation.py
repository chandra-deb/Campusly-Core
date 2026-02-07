from typing import List

from app.models.enums import Department
from app.exceptions import ValidationError


def allowed_departments() -> List[str]:
    """Return the list of allowed department values (strings)."""
    return [d.value for d in Department]


def validate_department(value: str) -> None:
    """Validate a department value. Raise ValidationError with details if invalid."""
    allowed = allowed_departments()
    if value not in allowed:
        raise ValidationError(
            f"Invalid department: {value}",
            details={"allowed_departments": allowed},
        )
