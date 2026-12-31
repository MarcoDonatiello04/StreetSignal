
from datetime import datetime
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)


class Road(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class NewRoad(Road):
    """Strada di una nuova segnalazione. Il limite non vale per Road: i Report già salvati
    con un nome più lungo devono restare leggibili."""

    name: str | None = Field(default=None, max_length=120)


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
    "slow_traffic",
    "traffic_jam",
    "accident",
    "roadworks",
    "road_closed",
    "vehicle_stopped",
    "weather",
    "pothole",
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

    description: str | None = Field(
        default=None,
        max_length=500
    )

    road: NewRoad | None = None

    location: GeoJSONPoint


class QueuedReport(BaseModel):
    """Corpo del messaggio in coda. Id e data nascono prima dell'invio: se il messaggio viene
    elaborato più volte, la segnalazione resta la stessa."""

    model_config = ConfigDict(extra="forbid")

    reportId: str = Field(min_length=1)
    userId: str = Field(min_length=1)
    createdAt: AwareDatetime
    report: ReportCreate


class ReportAccepted(BaseModel):
    """Risposta 202: la segnalazione è in coda e non è ancora leggibile con GET /reports/{id}."""

    reportId: str


class _SavedReport(ReportCreate):
    id: str
    eventId: str = Field(min_length=1)
    road: Road | None = None
    geoCell: str
    createdAt: datetime
    # Valorizzato quando l'autore ritira la segnalazione: da quel momento non conta più
    # per l'aggregazione, i conteggi e la posizione dell'Event (il documento resta per storico)
    withdrawnAt: datetime | None = None

    ttl: int = Field(gt=0)


class Report(_SavedReport):
    """Segnalazione individuale: `location` conserva le coordinate originali dell'utente."""

    userId: str = Field(min_length=1)


class ReportResponse(_SavedReport):
    """Report restituito dalle API: al posto di userId dice solo se è di chi lo richiede."""

    mine: bool

    @classmethod
    def from_report(cls, report: Report, user_id: str | None) -> "ReportResponse":
        return cls(**report.model_dump(exclude={"userId"}), mine=report.userId == user_id)
