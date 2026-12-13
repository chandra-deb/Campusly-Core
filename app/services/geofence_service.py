"""
Check-in geofence evaluation.

Location is always validated on the server. The client may pre-check locally
for UX, but a client-supplied "inside" flag is never trusted.

Policy:
- OFF: no evaluation; nothing is stored.
- ADVISORY: evaluate and record the result, never block the check-in.
- ENFORCED: reject a failed evaluation with a structured error.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Optional

from app.exceptions import ValidationError
from app.models.enums import GeofenceMode, GeofenceResult
from app.schemas.attendance import LocationFields
from app.utils.datetime_utils import ensure_timezone_aware


EARTH_RADIUS_M = 6_371_000
MAX_ACCURACY_M = 100.0
MAX_LOCATION_AGE_SECONDS = 60
ACCURACY_BUFFER_M = 30.0


@dataclass
class GeofenceEvaluation:
    result: Optional[GeofenceResult]
    distance_m: Optional[float] = None
    accuracy_m: Optional[float] = None
    location_captured_at: Optional[datetime] = None

    def apply_to(self, check) -> None:
        """Copy audit fields onto an AttendanceCheck before it is flushed."""
        check.distance_m = self.distance_m
        check.accuracy_m = self.accuracy_m
        check.location_captured_at = self.location_captured_at
        check.geofence_result = self.result.value if self.result else None


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS-84 points, in meters."""
    p1, p2 = radians(lat1), radians(lat2)
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(p1) * cos(p2) * sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * asin(sqrt(a))


def evaluate_geofence(session_obj, location: LocationFields | None) -> GeofenceEvaluation:
    """Evaluate a check-in location against a session's geofence."""
    mode = session_obj.geofence_mode
    if mode == GeofenceMode.OFF:
        return GeofenceEvaluation(result=None)

    if (
        session_obj.latitude is None
        or session_obj.longitude is None
        or session_obj.radius_m is None
    ):
        raise ValidationError(
            "This check-in zone is misconfigured. Contact the organizer.",
            details={"error_code": "GEOFENCE_MISCONFIGURED"},
        )

    accuracy = location.accuracy_m if location else None
    captured_at = ensure_timezone_aware(location.location_captured_at) if location and location.location_captured_at else None
    evaluation = GeofenceEvaluation(
        result=GeofenceResult.PASS,
        accuracy_m=accuracy,
        location_captured_at=captured_at,
    )

    reasons = []
    if location is None or location.latitude is None or location.longitude is None:
        evaluation.result = GeofenceResult.MISSING
        reasons.append(
            ("LOCATION_REQUIRED", "Location is required for this check-in. Enable location or ask a volunteer to mark you.")
        )
    else:
        evaluation.distance_m = haversine_m(
            session_obj.latitude,
            session_obj.longitude,
            location.latitude,
            location.longitude,
        )
        if accuracy is not None and accuracy > MAX_ACCURACY_M:
            evaluation.result = GeofenceResult.INACCURATE
            reasons.append(
                ("LOCATION_INACCURATE", "Your location signal is too weak. Move outdoors or ask a volunteer to mark you.")
            )
        elif captured_at is not None:
            age = (datetime.now(timezone.utc) - captured_at).total_seconds()
            if age > MAX_LOCATION_AGE_SECONDS:
                evaluation.result = GeofenceResult.STALE
                reasons.append(
                    ("LOCATION_STALE", "Your location reading is too old. Please scan again.")
                )
        allowed = session_obj.radius_m + min(accuracy or 0.0, ACCURACY_BUFFER_M)
        if evaluation.distance_m > allowed:
            evaluation.result = GeofenceResult.OUTSIDE
            reasons.append(
                ("OUTSIDE_GEOFENCE", "You are outside the check-in area. Move closer to the venue.")
            )

    if reasons and mode == GeofenceMode.ENFORCED:
        code, message = reasons[0]
        raise ValidationError(
            message,
            details={
                "error_code": code,
                "radius_m": session_obj.radius_m,
                "distance_m": round(evaluation.distance_m, 1) if evaluation.distance_m is not None else None,
            },
        )
    return evaluation
