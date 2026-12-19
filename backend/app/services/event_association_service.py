"""Creazione di un Report e sua associazione a un Event nuovo o esistente."""
import logging
from datetime import datetime, timezone
from uuid import uuid4

from azure.cosmos.exceptions import CosmosResourceExistsError

from app.core.config import EVENT_AGGREGATION_DISTANCE_M
from app.database.cosmos_operations import create_item, delete_item, patch_item
from app.schemas.event import Event, EventParticipant
from app.schemas.report import Report, ReportCreate
from app.services.events_service import find_candidate_events, get_reports_by_event
from app.services.reports_service import TTL_BY_EVENT, create_report
from app.utils.geohash_utils import haversine_distance_m

logger = logging.getLogger(__name__)


def select_event(
    candidates: list[tuple[Event, float]],
    reports_by_event: dict[str, list[Report]],
    latitude: float,
    longitude: float,
    max_distance_m: float,
) -> Event | None:
    """Sceglie l'Event più vicino in cui TUTTI i Report validi distano al più max_distance_m.

    Confrontare il punto con ogni Report (e non solo con la posizione dell'Event o con
    l'ultimo Report) impedisce le aggregazioni a catena. `candidates` è già ordinato
    per distanza dalla posizione dell'Event; un Event senza Report validi è scartato.
    """
    for event, _distance in candidates:
        reports = reports_by_event.get(event.id) or []
        if reports and all(
            haversine_distance_m(
                latitude, longitude, r.location.coordinates[1], r.location.coordinates[0]
            )
            <= max_distance_m
            for r in reports
        ):
            return event
    return None


async def _compensate(*deletions: tuple[str, str, str]) -> None:
    """Annulla le scritture già fatte; un errore qui viene registrato ma non nasconde quello originale."""
    for item_id, partition_key, container_name in deletions:
        try:
            await delete_item(item_id, partition_key, container_name=container_name)
        except Exception:
            logger.exception(
                "Compensazione fallita: %s/%s non eliminato (container=%s)",
                partition_key, item_id, container_name,
            )


async def _register_participant(event_id: str, user_id: str, now: datetime, ttl: int) -> bool:
    """Registra l'utente nell'Event. Restituisce True se è un partecipante nuovo."""
    participant = EventParticipant(
        eventId=event_id, userId=user_id, firstReportedAt=now, lastReportedAt=now, ttl=ttl
    )
    try:
        await create_item(
            participant.model_dump(mode="json"),
            container_name="participants",
            partition_key_field="eventId",
        )
        return True
    except CosmosResourceExistsError:
        # Già partecipante: aggiorna lastReportedAt, che rinnova anche il TTL del documento
        try:
            await patch_item(
                user_id, event_id,
                [{"op": "set", "path": "/lastReportedAt", "value": now.isoformat()}],
                container_name="participants",
            )
        except Exception:
            logger.warning("Aggiornamento partecipante %s/%s non riuscito", event_id, user_id)
        return False


async def _create_with_new_event(data: ReportCreate, user_id: str, now: datetime) -> Report:
    """Crea Event, partecipante e Report; se una scrittura fallisce annulla le precedenti."""
    ttl = TTL_BY_EVENT[data.eventType]
    event_id = str(uuid4())
    report = create_report(data, user_id=user_id, event_id=event_id)
    event = Event(
        id=event_id,
        geoCell=report.geoCell,
        eventType=data.eventType,
        severity=data.severity,
        location=data.location,  # posizione della prima segnalazione
        reportCount=1,
        uniqueReporterCount=1,
        firstReportedAt=now,
        lastReportedAt=now,
        createdAt=now,
        updatedAt=now,
        ttl=ttl,
    )

    # L'Event viene scritto per primo: un Report non può mai puntare a un Event inesistente
    await create_item(event.model_dump(mode="json"), container_name="events")
    try:
        await _register_participant(event_id, user_id, now, ttl)
        await create_item(report.model_dump(mode="json"))
    except Exception:
        await _compensate(
            (user_id, event_id, "participants"),
            (event_id, event.geoCell, "events"),
        )
        raise
    return report


async def _attach_to_event(
    data: ReportCreate, user_id: str, event: Event, now: datetime
) -> Report:
    """Salva il Report sull'Event esistente e aggiorna i contatori in modo atomico."""
    ttl = TTL_BY_EVENT[data.eventType]
    report = create_report(data, user_id=user_id, event_id=event.id)

    is_new_user = await _register_participant(event.id, user_id, now, ttl)
    participant_undo = [(user_id, event.id, "participants")] if is_new_user else []

    try:
        await create_item(report.model_dump(mode="json"))
    except Exception:
        await _compensate(*participant_undo)
        raise

    operations = [
        {"op": "incr", "path": "/reportCount", "value": 1},
        {"op": "set", "path": "/lastReportedAt", "value": now.isoformat()},
        {"op": "set", "path": "/updatedAt", "value": now.isoformat()},
        {"op": "set", "path": "/ttl", "value": ttl},
    ]
    if is_new_user:
        operations.append({"op": "incr", "path": "/uniqueReporterCount", "value": 1})

    try:
        # incr è atomico lato Cosmos: report simultanei non perdono incrementi
        updated = await patch_item(event.id, event.geoCell, operations, container_name="events")
    except Exception:
        await _compensate((report.id, report.geoCell, "reports"), *participant_undo)
        raise

    # Lo stato salvato serve alle query; il modello lo ricalcola comunque dai contatori
    status = Event.model_validate(updated).status
    if updated.get("status") != status:
        try:
            await patch_item(
                event.id, event.geoCell,
                [{"op": "set", "path": "/status", "value": status}],
                container_name="events",
            )
        except Exception:
            logger.warning("Aggiornamento stato dell'Event %s non riuscito", event.id)
    return report


async def submit_report(data: ReportCreate, user_id: str) -> Report:
    """Salva una nuova segnalazione associandola all'Event compatibile più vicino o a uno nuovo."""
    longitude, latitude = data.location.coordinates
    radius = EVENT_AGGREGATION_DISTANCE_M
    now = datetime.now(timezone.utc)

    candidates = await find_candidate_events(longitude, latitude, data.eventType, radius)
    reports_by_event = await get_reports_by_event(
        [event.id for event, _ in candidates], longitude, latitude, radius
    )
    event = select_event(candidates, reports_by_event, latitude, longitude, radius)

    if event is None:
        return await _create_with_new_event(data, user_id, now)
    return await _attach_to_event(data, user_id, event, now)
