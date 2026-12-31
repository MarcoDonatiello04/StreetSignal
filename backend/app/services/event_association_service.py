"""Creazione di un Report e sua associazione a un Event nuovo o esistente."""
import logging
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
)

from app.core.config import AGGREGATION_DISTANCE_BY_EVENT, TTL_BY_EVENT
from app.database.cosmos_operations import (
    create_item,
    delete_item,
    patch_item,
    query_items,
    replace_item,
)
from app.schemas.event import Event, EventParticipant
from app.schemas.report import QueuedReport, Report, ReportCreate
from app.services.events_service import (
    find_candidate_events,
    get_reports_by_event,
    get_stored_event,
    has_expired_reports,
    recalculate_event,
    update_event_with_report,
)
from app.services.reports_service import compute_geo_cell, create_report, parse_report_item
from app.utils.geohash_utils import haversine_distance_m

logger = logging.getLogger(__name__)


class ReportNotFoundError(Exception):
    """La segnalazione da ritirare non esiste."""


class ReportOwnershipError(Exception):
    """Solo l'autore può ritirare la propria segnalazione."""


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
    per distanza dalla posizione media dell'Event; un Event senza Report validi è scartato.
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
                # Niente id: per un partecipante è lo userId
                "Compensazione fallita: documento non eliminato (partition_key=%s, container=%s)",
                partition_key, container_name,
            )


async def _register_participant(event_id: str, user_id: str, now: datetime, ttl: int) -> bool:
    """Registra l'utente nell'Event in modo idempotente. True se il documento è stato creato ora.

    id = userId nella partizione /eventId: la create stessa è il controllo "ha già partecipato?",
    senza finestra tra lettura e scrittura; due richieste concorrenti dello stesso utente
    ottengono una 201 e una 409.
    """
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
            # userId è un identificativo personale: non va nei log
            logger.warning("Aggiornamento di un partecipante dell'Event %s non riuscito", event_id)
        return False


async def _create_with_new_event(
    data: ReportCreate, user_id: str, now: datetime, report_id: str, created_at: datetime
) -> Report:
    """Crea Event, partecipante e Report; se una scrittura fallisce annulla le precedenti."""
    # Stesso id del Report: un nuovo tentativo ritrova il proprio Event invece di crearne un altro
    event_id = report_id
    report = create_report(data, user_id, event_id, report_id, created_at)
    event = Event(
        id=event_id,
        geoCell=report.geoCell,
        eventType=data.eventType,
        severity=data.severity,
        # La posizione (media) coincide con le coordinate della prima segnalazione
        latitudeSum=data.location.coordinates[1],
        longitudeSum=data.location.coordinates[0],
        reportIds=[report.id],
        countedUserIds=[user_id],
        # Stessi istanti del Report: la scadenza dell'Event coincide con quella del Report
        firstReportedAt=report.createdAt,
        lastReportedAt=report.createdAt,
        createdAt=now,
        updatedAt=now,
        ttl=report.ttl,
    )

    # L'Event viene scritto per primo: un Report non può mai puntare a un Event inesistente
    try:
        await create_item(event.model_dump(mode="json"), container_name="events")
    except CosmosResourceExistsError:
        pass  # lasciato da un tentativo interrotto di questa stessa segnalazione
    try:
        await _register_participant(event_id, user_id, now, TTL_BY_EVENT[data.eventType])
        await create_item(report.model_dump(mode="json"))
    except CosmosResourceExistsError:
        raise  # l'ha salvata un'altra esecuzione: annullare cancellerebbe il suo Event
    except Exception:
        await _compensate(
            (user_id, event_id, "participants"),
            (event_id, event.geoCell, "events"),
        )
        raise
    return report


async def _attach_to_event(
    data: ReportCreate, user_id: str, event: Event, now: datetime, report_id: str, created_at: datetime
) -> Report:
    """Salva il Report sull'Event esistente e aggiorna l'Event con controllo ETag."""
    ttl = TTL_BY_EVENT[data.eventType]
    report = create_report(data, user_id, event.id, report_id, created_at)

    # Il contatore non dipende dall'esito di questa create ma da countedUserIds nell'Event:
    # se un tentativo precedente ha registrato il partecipante senza riuscire ad aggiornare
    # l'Event (409 qui, utente non conteggiato), l'aggiornamento qui sotto lo recupera.
    is_new_participant = await _register_participant(event.id, user_id, now, ttl)
    participant_undo = [(user_id, event.id, "participants")] if is_new_participant else []

    try:
        await create_item(report.model_dump(mode="json"))
    except CosmosResourceExistsError:
        raise  # l'ha salvata un'altra esecuzione: il partecipante serve a lei
    except Exception:
        await _compensate(*participant_undo)
        raise

    try:
        if has_expired_reports(event, now):
            # L'Event conta Report già scaduti: ricalcolo completo (include il nuovo Report)
            await recalculate_event(event.id, event.geoCell)
        else:
            await update_event_with_report(event.id, event.geoCell, report)
    except Exception:
        await _compensate((report.id, report.geoCell, "reports"), *participant_undo)
        raise
    return report


async def submit_report(
    data: ReportCreate,
    user_id: str,
    report_id: str | None = None,
    created_at: datetime | None = None,
) -> Report:
    """Salva una nuova segnalazione associandola all'Event compatibile più vicino o a uno nuovo.

    `report_id` e `created_at` arrivano dalla coda; nel salvataggio diretto nascono qui.
    """
    longitude, latitude = data.location.coordinates
    radius = AGGREGATION_DISTANCE_BY_EVENT[data.eventType]
    now = datetime.now(timezone.utc)
    report_id = report_id or str(uuid4())
    created_at = created_at or now

    # Filtro largo (2 * raggio): la media può spostarsi; la regola esatta la applica select_event
    candidates = await find_candidate_events(longitude, latitude, data.eventType, 2 * radius)
    reports_by_event = await get_reports_by_event(
        [event.id for event, _ in candidates], longitude, latitude, radius
    )
    event = select_event(candidates, reports_by_event, latitude, longitude, radius)

    if event is None:
        return await _create_with_new_event(data, user_id, now, report_id, created_at)
    return await _attach_to_event(data, user_id, event, now, report_id, created_at)


async def process_queued_report(queued: QueuedReport) -> None:
    """Salva una segnalazione letta dalla coda. Ripeterla è sicuro: non crea doppioni.

    Presuppone una sola elaborazione alla volta per zona (sessioni Service Bus).
    """
    data = queued.report
    if datetime.now(timezone.utc) >= queued.createdAt + timedelta(seconds=TTL_BY_EVENT[data.eventType]):
        logger.warning("Segnalazione %s già scaduta: non salvata", queued.reportId)
        return

    longitude, latitude = data.location.coordinates
    # Query e non lettura puntuale: per una nuova segnalazione "non trovata" è l'esito normale
    items = await query_items(
        "SELECT * FROM c WHERE c.id = @id",
        parameters=[{"name": "@id", "value": queued.reportId}],
        partition_key=compute_geo_cell(longitude, latitude),
    )
    saved = parse_report_item(items[0]) if items else None
    if saved is not None:
        event = await get_stored_event(saved.eventId)
        if event is not None or saved.withdrawnAt is not None:
            # Tentativo precedente interrotto prima di aggiornare l'Event
            if event is not None and saved.withdrawnAt is None and saved.id not in event.reportIds:
                await recalculate_event(event.id, event.geoCell)
            logger.info("Segnalazione %s già salvata", queued.reportId)
            return
        # Senza Event non comparirebbe sulla mappa: la salva da capo
        await delete_item(saved.id, saved.geoCell)

    await submit_report(data, queued.userId, queued.reportId, queued.createdAt)
    logger.info("Segnalazione %s salvata", queued.reportId)


async def withdraw_report(report_id: str, user_id: str | None) -> Report:
    """Ritira una segnalazione e riallinea il suo Event.

    1. Il Report viene marcato con withdrawnAt (scrittura con ETag): da quel momento è escluso
       da aggregazione, conteggi, media e liste.
    2. L'Event viene ricalcolato dai Report ancora validi: reportCount, utenti distinti,
       posizione media, severity e stato (una conferma può tornare pending). Se non resta
       alcun Report valido, l'Event viene eliminato.
    L'operazione è idempotente: se il ricalcolo fallisce, ripeterla completa l'allineamento.
    """
    started = time.perf_counter()
    now = datetime.now(timezone.utc)
    for _attempt in range(2):
        items = await query_items(
            "SELECT * FROM c WHERE c.id = @id",
            parameters=[{"name": "@id", "value": report_id}],
        )
        report = parse_report_item(items[0]) if items else None
        if report is None:
            raise ReportNotFoundError(report_id)
        if report.userId != user_id:
            raise ReportOwnershipError(report_id)
        if report.withdrawnAt is not None:
            break
        withdrawn = report.model_copy(update={"withdrawnAt": now})
        try:
            await replace_item(withdrawn.model_dump(mode="json"), items[0]["_etag"])
            report = withdrawn
            break
        except CosmosAccessConditionFailedError:
            continue  # ritiro concorrente della stessa segnalazione: rilegge
    else:
        raise ReportNotFoundError(report_id)

    # Event come salvato: se non ha più Report validi va comunque trovato, per eliminarlo
    event = await get_stored_event(report.eventId)
    rebuilt = await recalculate_event(event.id, event.geoCell) if event is not None else None
    # Metrica dell'esito, senza userId: quante segnalazioni restano e se l'Event è sopravvissuto
    logger.info(
        "[Metriche] Ritiro segnalazione | evento: %s | segnalazioni rimaste: %d | utenti: %d | stato: %s | durata: %.0f ms",
        "aggiornato" if rebuilt else "eliminato",
        rebuilt.reportCount if rebuilt else 0,
        rebuilt.uniqueReporterCount if rebuilt else 0,
        rebuilt.status if rebuilt else "-",
        (time.perf_counter() - started) * 1000,
    )
    return report
