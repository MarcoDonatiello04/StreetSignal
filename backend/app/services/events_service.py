import logging
from datetime import datetime, timezone
from typing import Literal

from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceNotFoundError,
)

from app.core.config import (
    EVENT_AGGREGATION_DISTANCE_M,
    EVENT_UPDATE_MAX_ATTEMPTS,
    GEOCELL_PRECISION,
)
from app.database.cosmos_operations import (
    get_item,
    get_items_by_geocells,
    query_items,
    replace_item,
)
from app.schemas.event import Event, combine_severity
from app.schemas.report import EventType, Report

EventStatus = Literal["pending", "confirmed"]
from app.services.reports_service import parse_report_item
from app.utils.geohash_utils import get_search_geohashes, haversine_distance_m

logger = logging.getLogger(__name__)


class EventUpdateConflictError(Exception):
    """L'Event è stato modificato da altre richieste per troppi tentativi consecutivi."""


def filter_events_by_distance(
    events: list[Event],
    latitude: float,
    longitude: float,
    max_distance_m: float,
) -> list[tuple[Event, float]]:
    """Tiene gli Event entro max_distance_m dal punto, ordinati dal più vicino.

    Restituisce coppie (evento, distanza in metri) calcolate sulle coordinate effettive.
    """
    candidates: list[tuple[Event, float]] = []
    for event in events:
        event_lon, event_lat = event.location.coordinates  # GeoJSON: [lon, lat]
        distance = haversine_distance_m(latitude, longitude, event_lat, event_lon)
        if distance <= max_distance_m:
            candidates.append((event, distance))
    candidates.sort(key=lambda pair: pair[1])
    return candidates


async def find_candidate_events(
    longitude: float,
    latitude: float,
    event_type: EventType,
    max_distance_m: float = EVENT_AGGREGATION_DISTANCE_M,
) -> list[tuple[Event, float]]:
    """Trova tutti gli Event dello stesso tipo entro max_distance_m da una nuova segnalazione.

    Interroga la cella della segnalazione e quelle adiacenti (una query single-partition
    per cella, filtrata per eventType lato Cosmos) e decide con la distanza Haversine.
    """
    geocells = get_search_geohashes(latitude, longitude, max_distance_m, GEOCELL_PRECISION)
    items = await get_items_by_geocells(
        geocells,
        query="SELECT * FROM c WHERE c.eventType = @eventType",
        parameters=[{"name": "@eventType", "value": event_type}],
        container_name="events",
    )
    events = [Event.model_validate(item) for item in items]
    return filter_events_by_distance(events, latitude, longitude, max_distance_m)


async def get_reports_by_event(
    event_ids: list[str],
    longitude: float,
    latitude: float,
    max_distance_m: float = EVENT_AGGREGATION_DISTANCE_M,
) -> dict[str, list[Report]]:
    """Recupera i Report validi associati agli Event indicati, raggruppati per eventId.

    I Report validi di un Event distano a coppie al più max_distance_m (regola anti-catena).
    Se l'Event è compatibile, tutti i suoi Report stanno entro max_distance_m dal punto; se uno
    sta entro max_distance_m, gli altri stanno entro 2 * max_distance_m. Cercare entro
    2 * max_distance_m basta quindi a vedere tutti i Report che decidono la compatibilità.
    """
    if not event_ids:
        return {}
    geocells = get_search_geohashes(latitude, longitude, 2 * max_distance_m, GEOCELL_PRECISION)
    items = await get_items_by_geocells(
        geocells,
        query="SELECT * FROM c WHERE ARRAY_CONTAINS(@eventIds, c.eventId)",
        parameters=[{"name": "@eventIds", "value": list(event_ids)}],
        container_name="reports",
    )
    grouped: dict[str, list[Report]] = {event_id: [] for event_id in event_ids}
    for item in items:
        report = parse_report_item(item)
        if report is not None and report.eventId in grouped:
            grouped[report.eventId].append(report)
    return grouped


def add_report_to_event(event: Event, report: Report, now: datetime) -> Event:
    """Nuovo stato dell'Event dopo l'associazione di un Report (aggiornamento incrementale).

    La media si ottiene da somme delle coordinate originali, non mediando la vecchia media.
    L'utente entra nel conteggio solo se non c'è già: riapplicare la stessa modifica
    (retry dopo 412, richieste concorrenti dello stesso utente) non lo conta due volte.
    """
    longitude, latitude = report.location.coordinates
    counted = event.countedUserIds
    if report.userId not in counted:
        counted = [*counted, report.userId]
    return Event.model_validate({
        **event.model_dump(),
        "latitudeSum": event.latitudeSum + latitude,
        "longitudeSum": event.longitudeSum + longitude,
        "reportCount": event.reportCount + 1,
        "countedUserIds": counted,
        "severity": combine_severity(event.severity, report.severity),
        "lastReportedAt": max(event.lastReportedAt, report.createdAt),
        "updatedAt": now,
        "ttl": report.ttl,
    })


def rebuild_event_from_reports(event: Event, reports: list[Report], now: datetime) -> Event | None:
    """Ricalcola da zero posizione, contatori, date e severity a partire dai Report validi.

    Restituisce None se l'Event non ha più Report validi.
    """
    if not reports:
        return None
    severity = reports[0].severity
    for r in reports[1:]:
        severity = combine_severity(severity, r.severity)
    return Event.model_validate({
        **event.model_dump(),
        "latitudeSum": sum(r.location.coordinates[1] for r in reports),
        "longitudeSum": sum(r.location.coordinates[0] for r in reports),
        "reportCount": len(reports),
        "countedUserIds": sorted({r.userId for r in reports}),
        "severity": severity,
        "firstReportedAt": min(r.createdAt for r in reports),
        "lastReportedAt": max(r.createdAt for r in reports),
        "updatedAt": now,
    })


async def _update_event(event_id: str, geo_cell: str, change) -> Event | None:
    """Legge l'Event, applica `change(event) -> Event | None` e lo salva con controllo ETag.

    Su 412 (Event modificato da un'altra richiesta) rilegge e riapplica la modifica, così
    nessun aggiornamento concorrente viene sovrascritto.
    """
    for attempt in range(1, EVENT_UPDATE_MAX_ATTEMPTS + 1):
        doc = await get_item(event_id, geo_cell, container_name="events")
        updated = change(Event.model_validate(doc))
        if updated is None:
            return None
        try:
            saved = await replace_item(
                updated.model_dump(mode="json"), doc["_etag"], container_name="events"
            )
            return Event.model_validate(saved)
        except CosmosAccessConditionFailedError:
            logger.info("Conflitto ETag sull'Event %s (tentativo %d)", event_id, attempt)
    raise EventUpdateConflictError(event_id)


async def update_event_with_report(event_id: str, geo_cell: str, report: Report) -> Event:
    """Aggiorna l'Event dopo l'associazione di un Report, gestendo la concorrenza con gli ETag."""
    now = datetime.now(timezone.utc)
    return await _update_event(
        event_id, geo_cell, lambda event: add_report_to_event(event, report, now)
    )


async def recalculate_event(event_id: str, geo_cell: str) -> Event | None:
    """Ricalcolo completo di un Event dai suoi Report validi, per correggere inconsistenze.

    Usa una query cross-partition su Reports (eventId): adatta a correzioni puntuali,
    non al percorso di creazione. Se non restano Report validi l'Event non viene modificato.
    """
    items = await query_items(
        "SELECT * FROM c WHERE c.eventId = @eventId",
        parameters=[{"name": "@eventId", "value": event_id}],
        container_name="reports",
    )
    reports = [r for r in map(parse_report_item, items) if r is not None]
    now = datetime.now(timezone.utc)
    result = await _update_event(
        event_id, geo_cell, lambda event: rebuild_event_from_reports(event, reports, now)
    )
    if result is None:
        logger.warning("Event %s senza Report validi: nessun ricalcolo eseguito", event_id)
    return result


def _event_filters(
    event_type: EventType | None, status: EventStatus | None
) -> tuple[str, list[dict]]:
    """Clausola WHERE parametrizzata per i filtri opzionali su tipologia e stato."""
    conditions, parameters = [], []
    if event_type is not None:
        conditions.append("c.eventType = @eventType")
        parameters.append({"name": "@eventType", "value": event_type})
    if status is not None:
        conditions.append("c.status = @status")
        parameters.append({"name": "@status", "value": status})
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return where, parameters


async def get_events(
    event_type: EventType | None = None, status: EventStatus | None = None
) -> list[Event]:
    """Tutti gli Event, filtrati per tipologia e stato (query cross-partition)."""
    where, parameters = _event_filters(event_type, status)
    items = await query_items(
        f"SELECT * FROM c{where}", parameters=parameters, container_name="events"
    )
    return [Event.model_validate(item) for item in items]


async def get_nearby_events(
    latitude: float,
    longitude: float,
    radius: float,
    event_type: EventType | None = None,
    status: EventStatus | None = None,
) -> list[Event]:
    """Event la cui posizione media dista al più `radius` metri, dal più vicino."""
    geocells = get_search_geohashes(latitude, longitude, radius, GEOCELL_PRECISION)
    where, parameters = _event_filters(event_type, status)
    items = await get_items_by_geocells(
        geocells,
        query=f"SELECT * FROM c{where}",
        parameters=parameters,
        container_name="events",
    )
    events = [Event.model_validate(item) for item in items]
    return [event for event, _ in filter_events_by_distance(events, latitude, longitude, radius)]


async def get_event_by_id(event_id: str, geo_cell: str | None = None) -> Event | None:
    """Dettaglio di un Event: lettura puntuale se si conosce la geoCell, altrimenti query per id."""
    if geo_cell is not None:
        try:
            return Event.model_validate(await get_item(event_id, geo_cell, container_name="events"))
        except CosmosResourceNotFoundError:
            return None
    items = await query_items(
        "SELECT * FROM c WHERE c.id = @id",
        parameters=[{"name": "@id", "value": event_id}],
        container_name="events",
    )
    return Event.model_validate(items[0]) if items else None


async def get_event_reports(event_id: str) -> list[Report]:
    """Report validi di un Event, dal più recente (query cross-partition su eventId)."""
    items = await query_items(
        "SELECT * FROM c WHERE c.eventId = @eventId",
        parameters=[{"name": "@eventId", "value": event_id}],
        container_name="reports",
    )
    reports = [r for r in map(parse_report_item, items) if r is not None]
    reports.sort(key=lambda r: r.createdAt, reverse=True)
    return reports
