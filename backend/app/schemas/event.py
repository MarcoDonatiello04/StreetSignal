from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

from app.schemas.report import (
    USER_ID_MAX_LENGTH,
    USER_ID_PATTERN,
    EventType,
    GeoJSONPoint,
    Severity,
)

# Numero minimo di utenti distinti per confermare un evento
CONFIRMATION_THRESHOLD = 3


class Event(BaseModel):
    """Problema stradale aggregato da più Report (container Events, partition key /geoCell)."""

    id: str
    geoCell: str
    eventType: EventType
    severity: Severity
    # Posizione rappresentativa dell'evento, GeoJSON [longitudine, latitudine]
    location: GeoJSONPoint
    reportCount: int = Field(ge=1)
    uniqueReporterCount: int = Field(ge=1)
    firstReportedAt: datetime
    lastReportedAt: datetime
    createdAt: datetime
    updatedAt: datetime
    ttl: int = Field(gt=0)

    # Derivato dai contatori: un valore "status" letto da Cosmos viene ignorato e ricalcolato
    @computed_field
    @property
    def status(self) -> Literal["pending", "confirmed"]:
        if self.uniqueReporterCount >= CONFIRMATION_THRESHOLD:
            return "confirmed"
        return "pending"

    @model_validator(mode="after")
    def check_counters_and_dates(self):
        if self.uniqueReporterCount > self.reportCount:
            raise ValueError("uniqueReporterCount non può superare reportCount")
        if self.lastReportedAt < self.firstReportedAt:
            raise ValueError("lastReportedAt non può precedere firstReportedAt")
        return self


class EventParticipant(BaseModel):
    """Utente distinto che ha segnalato un evento (container EventParticipants, partition key /eventId)."""

    eventId: str = Field(min_length=1)
    userId: str = Field(min_length=1, max_length=USER_ID_MAX_LENGTH, pattern=USER_ID_PATTERN)
    firstReportedAt: datetime
    lastReportedAt: datetime
    ttl: int = Field(gt=0)

    # id = userId: nella partizione /eventId la coppia (eventId, id) è unica,
    # quindi Cosmos rifiuta con 409 un secondo partecipante con lo stesso utente
    @computed_field
    @property
    def id(self) -> str:
        return self.userId
