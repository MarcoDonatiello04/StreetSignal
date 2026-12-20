from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, computed_field, model_validator

from app.core.config import TTL_BY_EVENT

from app.schemas.report import (
    USER_ID_MAX_LENGTH,
    USER_ID_PATTERN,
    EventType,
    GeoJSONPoint,
    Severity,
)

# Numero minimo di utenti distinti per confermare un evento
CONFIRMATION_THRESHOLD = 3

# Regola di severity dell'Event: vale la più alta ricevuta, non si abbassa mai
SEVERITY_RANK: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


def combine_severity(current: Severity, new: Severity) -> Severity:
    """Severity dell'Event dopo un nuovo Report: la maggiore tra le due."""
    return new if SEVERITY_RANK[new] > SEVERITY_RANK[current] else current


class Event(BaseModel):
    """Problema stradale aggregato da più Report (container Events, partition key /geoCell)."""

    id: str
    geoCell: str
    eventType: EventType
    severity: Severity
    # Somme delle coordinate originali dei Report: la media si aggiorna senza rileggerli
    latitudeSum: float
    longitudeSum: float
    # Report già applicati a somme e contatori. Rende idempotente l'aggiornamento per Report:
    # se un ricalcolo completo ha già incluso un Report, l'aggiornamento incrementale dello
    # stesso Report (ancora in corso) non lo conta una seconda volta.
    # shortcut: lista non limitata come countedUserIds; adeguata a decine/centinaia di Report
    reportIds: list[str] = Field(min_length=1)
    # Utenti già conteggiati in uniqueReporterCount. Sta nello stesso documento del contatore,
    # così "conta l'utente una sola volta" e "aggiorna il contatore" avvengono nella stessa
    # scrittura condizionata dall'ETag e restano idempotenti anche dopo errori parziali.
    # shortcut: lista non limitata, adeguata a decine/centinaia di utenti per Event;
    # oltre, spostare il conteggio su EventParticipants con un flag per documento
    countedUserIds: list[str] = Field(min_length=1)
    firstReportedAt: datetime
    lastReportedAt: datetime
    createdAt: datetime
    updatedAt: datetime
    ttl: int = Field(gt=0)

    # Posizione rappresentativa = media delle coordinate dei Report, GeoJSON [lon, lat].
    # Derivata dalle somme: un valore "location" letto da Cosmos viene ignorato e ricalcolato
    @computed_field
    @property
    def location(self) -> GeoJSONPoint:
        return GeoJSONPoint(
            coordinates=(
                self.longitudeSum / self.reportCount,
                self.latitudeSum / self.reportCount,
            )
        )

    # Scadenza dell'Event: vale quanto il suo Report più recente. Una nuova segnalazione
    # sposta lastReportedAt e quindi prolunga la validità. Derivata, mai letta da Cosmos
    @computed_field
    @property
    def expiresAt(self) -> datetime:
        return self.lastReportedAt + timedelta(seconds=TTL_BY_EVENT[self.eventType])

    # Derivato da reportIds: un valore letto da Cosmos viene ignorato e ricalcolato
    @computed_field
    @property
    def reportCount(self) -> int:
        return len(self.reportIds)

    # Derivato da countedUserIds: un valore letto da Cosmos viene ignorato e ricalcolato
    @computed_field
    @property
    def uniqueReporterCount(self) -> int:
        return len(self.countedUserIds)

    # Derivato dai contatori: un valore "status" letto da Cosmos viene ignorato e ricalcolato
    @computed_field
    @property
    def status(self) -> Literal["pending", "confirmed"]:
        if self.uniqueReporterCount >= CONFIRMATION_THRESHOLD:
            return "confirmed"
        return "pending"

    @model_validator(mode="after")
    def check_counters_and_dates(self):
        if len(set(self.countedUserIds)) != len(self.countedUserIds):
            raise ValueError("countedUserIds contiene utenti duplicati")
        if len(set(self.reportIds)) != len(self.reportIds):
            raise ValueError("reportIds contiene Report duplicati")
        if self.uniqueReporterCount > self.reportCount:
            raise ValueError("uniqueReporterCount non può superare reportCount")
        if self.lastReportedAt < self.firstReportedAt:
            raise ValueError("lastReportedAt non può precedere firstReportedAt")
        self.location  # la media deve essere una coordinata valida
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


class EventResponse(BaseModel):
    """Event restituito dalle API: un Event = un marker sulla mappa.

    Esclude i dati interni (countedUserIds, somme delle coordinate, ttl).
    """

    id: str
    eventType: EventType
    severity: Severity
    # Posizione media dei Report, GeoJSON [longitudine, latitudine]
    location: GeoJSONPoint
    reportCount: int
    uniqueReporterCount: int
    status: Literal["pending", "confirmed"]
    lastReportedAt: datetime
    firstReportedAt: datetime
    expiresAt: datetime
    createdAt: datetime
    updatedAt: datetime
    geoCell: str

    @classmethod
    def from_event(cls, event: Event) -> "EventResponse":
        return cls.model_validate(event.model_dump())
