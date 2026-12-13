"""Schemas for reusable venues and session check-in geofences."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class VenueCreateRequest(BaseModel):
    """Create a WGS-84 venue from a phone's current location."""

    name: str = Field(..., min_length=1, max_length=100)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    default_radius_m: int = Field(default=75, ge=10, le=500)
    # Omit for a campus-wide venue (admin only); presidents pass their org id.
    org_id: Optional[int] = Field(default=None)


class VenueUpdateRequest(BaseModel):
    """Partially update a venue. Coordinates are always WGS-84."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    default_radius_m: Optional[int] = Field(default=None, ge=10, le=500)

    @model_validator(mode="after")
    def at_least_one_field(self) -> "VenueUpdateRequest":
        if not any(
            value is not None
            for value in (self.name, self.latitude, self.longitude, self.default_radius_m)
        ):
            raise ValueError("Provide at least one field to update")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class VenueResponse(BaseModel):
    id: int
    name: str
    latitude: float
    longitude: float
    default_radius_m: int
    org_id: Optional[int] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GeofenceSetRequest(BaseModel):
    """Set a session's check-in zone from a saved venue or raw coordinates."""

    mode: str = Field(..., description="OFF, ADVISORY or ENFORCED")
    venue_id: Optional[int] = Field(default=None)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_m: Optional[int] = Field(default=None, ge=10, le=500)

    @model_validator(mode="after")
    def validate_source(self) -> "GeofenceSetRequest":
        if self.mode not in ("OFF", "ADVISORY", "ENFORCED"):
            raise ValueError("mode must be OFF, ADVISORY or ENFORCED")
        if self.mode == "OFF":
            return self
        from_venue = self.venue_id is not None
        from_coords = all(
            value is not None for value in (self.latitude, self.longitude, self.radius_m)
        )
        if from_venue == from_coords:
            raise ValueError("Provide either venue_id or latitude/longitude/radius_m, not both")
        return self


class GeofenceInfo(BaseModel):
    """Geofence as exposed on a session response."""

    mode: str
    venue_id: Optional[int] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius_m: Optional[int] = None

    @classmethod
    def from_session(cls, session_obj) -> "GeofenceInfo":
        return cls(
            mode=session_obj.geofence_mode,
            venue_id=session_obj.venue_id,
            latitude=session_obj.latitude,
            longitude=session_obj.longitude,
            radius_m=session_obj.radius_m,
        )
