import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Literal

from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceNotFoundError,
)

from app.core.config import (
    AGGREGATION_DISTANCE_BY_EVENT,
    EVENT_UPDATE_MAX_ATTEMPTS,
    GEOCELL_PRECISION,
    TTL_BY_EVENT,
)
from app.database.cosmos_operations import (
    delete_item,
    get_item,
    get_items_by_geocells,
    query_items,
    query_page,
    replace_item,
)
from app.schemas.event import Event, combine_severity
from app.schemas.report import EventType, Report

EventStatus = Literal["pending", "confirmed"]
from app.services.reports_service import parse_active_reports
from app.utils.geohash_utils import get_search_geohashes, haversine_distance_m

logger = logging.getLogger(__name__)


# --- Scadenza ---------------------------------------------------------------
# Ogni Report vale TTL_BY_EVENT[tipo] secondi dalla creazione (TTL Cosmos sul documento).
# Un Event vale finché vale il suo Report più recente: scade a lastReportedAt + TTL.
# Ogni nuova segnalazione sposta lastReportedAt e quindi prolunga la validità dell'Event.
# Il TTL del documento Event viene riscritto a ogni salvataggio come "secondi rimasti fino
# a expiresAt", perché Cosmos fa ripartire il conteggio del TTL da ogni scrittura.


def has_expired_reports(event: Event, now: datetime) -> bool:
    """True se il Report più vecchio conteggiato nell'Event è già scaduto.

    Tutti i Report di un Event hanno lo stesso tipo e quindi la stessa durata: il primo a
    scadere è quello di firstReportedAt. Da quel momento contatori, posizione, severity e
    stato includono una segnalazione non più valida e l'Event va ricalcolato.
    """
    return now >= event.firstReportedAt + timedelta(seconds=TTL_BY_EVENT[event.eventType])


def _remaining_ttl(event: Event, now: datetime) -> int:
    return max(1, math.ceil((event.expiresAt - now).total_seconds()))


class EventUpdateConflictError(Exception):
    """L'Event è stato modificato da altre richieste per troppi tentativi consecutivi."""


def parse_event_items(items: list[dict]) -> list[Event]:
    """Event letti da Cosmos, esclusi quelli di un tipo non più supportato (es. free_flow)."""
    return [Event.model_validate(item) for item in items if item.get("eventType") in TTL_BY_EVENT]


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
    max_distance_m: float,
) -> list[tuple[Event, float]]:
    """Trova tutti gli Event dello stesso tipo entro max_distance_m da una nuova segnalazione.

    Interroga con una sola query la cella della segnalazione e quelle adiacenti (filtrata
    per eventType lato Cosmos) e decide con la distanza Haversine.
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
    max_distance_m: float,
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
    for report in parse_active_reports(items):
        if report.eventId in grouped:
            grouped[report.eventId].append(report)
    return grouped


def add_report_to_event(event: Event, report: Report, now: datetime) -> Event:
    """Nuovo stato dell'Event dopo l'associazione di un Report (aggiornamento incrementale).

    La media si ottiene da somme delle coordinate originali, non mediando la vecchia media.
    L'utente entra nel conteggio solo se non c'è già: riapplicare la stessa modifica
    (retry dopo 412, richieste concorrenti dello stesso utente) non lo conta due volte.
    """
    if report.id in event.reportIds:
        return event  # già incluso (ricalcolo completo concorrente o retry): nessun doppio conteggio
    longitude, latitude = report.location.coordinates
    counted = event.countedUserIds
    if report.userId not in counted:
        counted = [*counted, report.userId]
    return Event.model_validate({
        **event.model_dump(),
        "latitudeSum": event.latitudeSum + latitude,
        "longitudeSum": event.longitudeSum + longitude,
        "reportIds": [*event.reportIds, report.id],
        "countedUserIds": counted,
        "severity": combine_severity(event.severity, report.severity),
        # Dalla coda una segnalazione può arrivare dopo una più recente di un'altra zona
        "firstReportedAt": min(event.firstReportedAt, report.createdAt),
        "lastReportedAt": max(event.lastReportedAt, report.createdAt),
        "updatedAt": now,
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
        "reportIds": [r.id for r in reports],
        "countedUserIds": sorted({r.userId for r in reports}),
        "severity": severity,
        "firstReportedAt": min(r.createdAt for r in reports),
        "lastReportedAt": max(r.createdAt for r in reports),
        "updatedAt": now,
    })


async def _update_event(event_id: str, geo_cell: str, change) -> Event | None:
    """Legge l'Event, applica `await change(event) -> Event | None` e lo salva con controllo ETag.

    Su 412 (Event modificato da un'altra richiesta) rilegge e riapplica la modifica, così
    nessun aggiornamento concorrente viene sovrascritto. Se `change` restituisce None
    l'Event non ha più Report validi e viene eliminato, sempre condizionato dall'ETag.
    """
    for attempt in range(1, EVENT_UPDATE_MAX_ATTEMPTS + 1):
        doc = await get_item(event_id, geo_cell, container_name="events")
        updated = await change(Event.model_validate(doc))
        try:
            if updated is None:
                await delete_item(event_id, geo_cell, container_name="events", etag=doc["_etag"])
                return None
            # Cosmos riparte da zero col TTL a ogni scrittura: lo riallinea alla scadenza reale
            updated = updated.model_copy(update={"ttl": _remaining_ttl(updated, datetime.now(timezone.utc))})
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

    async def change(event: Event) -> Event:
        return add_report_to_event(event, report, now)

    return await _update_event(event_id, geo_cell, change)


async def recalculate_event(event_id: str, geo_cell: str) -> Event | None:
    """Ricalcolo completo di un Event dai suoi Report validi (non ritirati).

    Serve dopo il ritiro di una segnalazione e per correggere inconsistenze lasciate da
    errori parziali. I Report vengono riletti a ogni tentativo, DOPO aver letto l'Event:
    un'associazione concorrente scrive il proprio Report prima di aggiornare l'Event, quindi
    o compare in questa lettura o cambia l'ETag e forza un nuovo tentativo.
    Se non restano Report validi l'Event viene eliminato e la funzione restituisce None.
    Usa una query cross-partition su Reports (eventId): adatta a operazioni puntuali.
    """
    now = datetime.now(timezone.utc)

    async def change(event: Event) -> Event | None:
        return rebuild_event_from_reports(event, await get_event_reports(event_id), now)

    try:
        result = await _update_event(event_id, geo_cell, change)
    except CosmosResourceNotFoundError:
        return None
    if result is None:
        logger.info("Event %s senza Report validi: eliminato", event_id)
    return result


def _status_in_query(status: EventStatus | None) -> bool:
    """Solo "confirmed" si può filtrare nella query, sullo stato salvato.

    Con le scadenze un Event può solo perdere conferme: chi è salvato "pending" lo è ancora,
    chi è salvato "confirmed" può essere tornato "pending". Cercando i "pending" nella query
    questi ultimi mancherebbero, quindi li seleziona refresh_expired dopo il ricalcolo.
    """
    return status == "confirmed"


def _event_filters(
    event_type: EventType | None, status: EventStatus | None
) -> tuple[str, list[dict]]:
    """Clausola WHERE parametrizzata per i filtri opzionali su tipologia e stato."""
    conditions, parameters = [], []
    if event_type is not None:
        conditions.append("c.eventType = @eventType")
        parameters.append({"name": "@eventType", "value": event_type})
    if _status_in_query(status):
        conditions.append("c.status = @status")
        parameters.append({"name": "@status", "value": status})
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return where, parameters


async def refresh_expired(events: list[Event], status: EventStatus | None = None) -> list[Event]:
    """Ricalcola in memoria gli Event che contano Report scaduti; scarta quelli senza Report validi.

    Non salva nulla: una lettura non deve consumare RU di scrittura. Il documento si riallinea
    alla prossima segnalazione o al prossimo ritiro, oppure sparisce con il suo TTL.
    Il filtro per stato si applica qui perché lo stato salvato può essere vecchio.
    """
    now = datetime.now(timezone.utc)
    stale = {e.id for e in events if has_expired_reports(e, now)}
    if stale:
        try:
            # Una sola query per tutti gli Event da ricalcolare
            items = await query_items(
                "SELECT * FROM c WHERE ARRAY_CONTAINS(@eventIds, c.eventId)",
                parameters=[{"name": "@eventIds", "value": sorted(stale)}],
                container_name="reports",
            )
        except Exception as error:
            # La lettura non deve fallire per un ricalcolo non riuscito: si riproverà alla prossima
            logger.warning("Ricalcolo di %d Event scaduti non riuscito: %s", len(stale), type(error).__name__)
        else:
            reports_by_event: dict[str, list[Report]] = {}
            for report in parse_active_reports(items):
                reports_by_event.setdefault(report.eventId, []).append(report)
            events = [
                rebuild_event_from_reports(e, reports_by_event.get(e.id, []), e.updatedAt)
                if e.id in stale else e
                for e in events
            ]
    return [e for e in events if e is not None and (status is None or e.status == status)]


def build_events_page_query(
    event_type: EventType | None, status: EventStatus | None
) -> tuple[str, list[dict]]:
    """Query della lista Event ordinata per lastReportedAt.

    I campi filtrati con uguaglianza compaiono anche nell'ORDER BY, prima di lastReportedAt,
    in ordine decrescente: l'ordine non cambia (hanno un solo valore) e Cosmos può usare
    l'indice composito (filtro..., lastReportedAt) invece di ordinare i documenti dopo averli letti.
    """
    where, parameters = _event_filters(event_type, status)
    filters = (("c.eventType", event_type is not None), ("c.status", _status_in_query(status)))
    columns = [column for column, used in filters if used]
    order_by = ", ".join(f"{column} DESC" for column in [*columns, "c.lastReportedAt"])
    return f"SELECT * FROM c{where} ORDER BY {order_by}", parameters


async def get_events_page(
    event_type: EventType | None = None,
    status: EventStatus | None = None,
    *,
    limit: int = 50,
    continuation_token: str | None = None,
) -> tuple[list[Event], str | None]:
    """Una pagina di Event, dal più recente.

    Una pagina può contenere meno di `limit` Event, anche nessuno, pur avendo una pagina
    successiva: dopo la lettura vengono scartati quelli senza più Report validi e quelli
    che, a ricalcolo fatto, non hanno lo stato richiesto.
    """
    query, parameters = build_events_page_query(event_type, status)
    items, next_token = await query_page(
        query,
        parameters,
        container_name="events",
        max_item_count=limit,
        continuation_token=continuation_token,
    )
    events = await refresh_expired(parse_event_items(items), status)
    return events, next_token


async def get_nearby_events(
    latitude: float,
    longitude: float,
    radius: float,
    event_type: EventType | None = None,
    status: EventStatus | None = None,
) -> list[Event]:
    """Event la cui posizione media dista al più `radius` metri, dal più vicino."""
    # geoCell è quella della prima segnalazione, che può distare dalla posizione media fino
    # alla distanza di aggregazione: senza questo margine un Event vicino sfuggirebbe
    # shortcut: se la prima segnalazione scade e le nuove si spostano, lo scarto può superare
    # il margine; se accade davvero, riassegnare la geoCell durante il ricalcolo
    margin = (
        AGGREGATION_DISTANCE_BY_EVENT[event_type]
        if event_type
        else max(AGGREGATION_DISTANCE_BY_EVENT.values())
    )
    geocells = get_search_geohashes(latitude, longitude, radius + margin, GEOCELL_PRECISION)
    where, parameters = _event_filters(event_type, status)
    items = await get_items_by_geocells(
        geocells,
        query=f"SELECT * FROM c{where}",
        parameters=parameters,
        container_name="events",
    )
    events = await refresh_expired(parse_event_items(items), status)
    return [event for event, _ in filter_events_by_distance(events, latitude, longitude, radius)]


async def get_stored_event(event_id: str, geo_cell: str | None = None) -> Event | None:
    """Event come salvato: lettura puntuale se si conosce la geoCell, altrimenti query per id."""
    if geo_cell is not None:
        try:
            items = [await get_item(event_id, geo_cell, container_name="events")]
        except CosmosResourceNotFoundError:
            return None
    else:
        items = await query_items(
            "SELECT * FROM c WHERE c.id = @id",
            parameters=[{"name": "@id", "value": event_id}],
            container_name="events",
        )
    events = parse_event_items(items)
    return events[0] if events else None


async def get_event_by_id(event_id: str, geo_cell: str | None = None) -> Event | None:
    """Dettaglio di un Event, ricalcolato se conta Report scaduti."""
    event = await get_stored_event(event_id, geo_cell)
    refreshed = await refresh_expired([event]) if event is not None else []
    return refreshed[0] if refreshed else None


async def get_event_reports(event_id: str) -> list[Report]:
    """Report validi di un Event, dal più recente (query cross-partition su eventId)."""
    items = await query_items(
        "SELECT * FROM c WHERE c.eventId = @eventId",
        parameters=[{"name": "@eventId", "value": event_id}],
        container_name="reports",
    )
    reports = parse_active_reports(items)
    reports.sort(key=lambda r: r.createdAt, reverse=True)
    return reports
