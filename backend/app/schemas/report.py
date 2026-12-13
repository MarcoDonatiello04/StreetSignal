
from datetime import datetime
from typing import Literal

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)


class Road(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    section: str | None = None
    kilometer: float | None = None


class GeoJSONPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["Point"] = "Point"

    coordinates: tuple[float, float] = Field(
        ...,
        description="Coordinate nel formato [longitudine, latitudine]"
    )

    @field_validator("coordinates")
    @classmethod
    def validate_coordinates(cls, value):
        longitude, latitude = value

        if not -180 <= longitude <= 180:
            raise ValueError("Longitudine non valida")

        if not -90 <= latitude <= 90:
            raise ValueError("Latitudine non valida")

        return value


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eventType: Literal[
        "free_flow",
        "slow_traffic",
        "traffic_jam",
        "accident",
        "roadworks",
        "road_closed",
        "vehicle_stopped",
        "weather",
    ]

    severity: Literal[
        "low",
        "medium",
        "high",
    ]

    direction: Literal[
        "northbound",
        "southbound",
        "both",
        "unknown",
    ] = "unknown"

    description: str | None = Field(
        default=None,
        max_length=500
    )

    road: Road | None = None

    location: GeoJSONPoint

    photoUrl: AnyHttpUrl | None = None


class Report(ReportCreate):
    id: str
    UserId: str
    geoCell: str
    createdAt: datetime

    status: Literal[
        "active",
        "closed",
    ] = "active"

    isVerified: bool = False

    ttl: int = Field(gt=0)
