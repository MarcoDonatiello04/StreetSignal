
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


# userId diventa l'id dei documenti EventParticipants: niente caratteri vietati negli id Cosmos
USER_ID_PATTERN = r"^[^/\\?#]+$"
USER_ID_MAX_LENGTH = 255

EventType = Literal[
    "free_flow",
    "slow_traffic",
    "traffic_jam",
    "accident",
    "roadworks",
    "road_closed",
    "vehicle_stopped",
    "weather",
]

Severity = Literal[
    "low",
    "medium",
    "high",
]


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eventType: EventType

    severity: Severity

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
    """Segnalazione individuale: `location` conserva le coordinate originali dell'utente."""

    id: str
    userId: str = Field(min_length=1)
    eventId: str = Field(min_length=1)
    geoCell: str
    createdAt: datetime
    # Valorizzato quando l'autore ritira la segnalazione: da quel momento non conta più
    # per l'aggregazione, i conteggi e la posizione dell'Event (il documento resta per storico)
    withdrawnAt: datetime | None = None

    ttl: int = Field(gt=0)
