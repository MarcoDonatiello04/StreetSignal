from fastapi import APIRouter, HTTPException, Query, status

from app.core.security import CurrentUserId
from app.database.cosmos_operations import InvalidContinuationTokenError
from app.schemas.event import EventResponse
from app.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_CONTINUATION_TOKEN_LENGTH,
    MAX_PAGE_SIZE,
    Page,
)
from app.schemas.report import EventType, ReportResponse
from app.services.events_service import (
    EventStatus,
    get_event_by_id,
    get_event_reports,
    get_events_page,
    get_nearby_events,
)

router = APIRouter(
    prefix="/events",
    tags=["Events"]
)


def _server_error(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)


@router.get("", response_model=Page[EventResponse])
async def list_events(
    eventType: EventType | None = None,
    event_status: EventStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    continuationToken: str | None = Query(default=None, max_length=MAX_CONTINUATION_TOKEN_LENGTH),
):
    """Una pagina di Event (un marker ciascuno), filtrabile per tipologia e stato.

    Per la pagina successiva ripetere la richiesta con gli stessi filtri e il continuationToken
    ricevuto; quando è null non ci sono altre pagine.
    """
    try:
        events, next_token = await get_events_page(
            event_type=eventType,
            status=event_status,
            limit=limit,
            continuation_token=continuationToken,
        )
    except InvalidContinuationTokenError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="continuationToken non valido")
    except Exception:
        raise _server_error("Errore durante il recupero degli eventi da Cosmos DB")
    return Page[EventResponse](
        items=[EventResponse.from_event(e) for e in events], continuationToken=next_token
    )


@router.get("/nearby", response_model=list[EventResponse])
async def list_nearby_events(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius: float = Query(default=1000, gt=0, le=5000),
    eventType: EventType | None = None,
    event_status: EventStatus | None = Query(default=None, alias="status"),
):
    """Event entro il raggio dalle coordinate indicate, ordinati dal più vicino."""
    try:
        events = await get_nearby_events(
            latitude=latitude,
            longitude=longitude,
            radius=radius,
            event_type=eventType,
            status=event_status,
        )
    except Exception:
        raise _server_error("Errore durante il recupero degli eventi nelle vicinanze da Cosmos DB")
    return [EventResponse.from_event(e) for e in events]


async def _get_event_or_404(event_id: str, geo_cell: str | None):
    try:
        event = await get_event_by_id(event_id, geo_cell)
    except Exception:
        raise _server_error("Errore durante il recupero dell'evento da Cosmos DB")
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evento non trovato")
    return event


@router.get("/{event_id}", response_model=EventResponse)
async def get_event(event_id: str, geoCell: str | None = None):
    """Dettaglio di un Event; passare geoCell permette una lettura puntuale più economica."""
    return EventResponse.from_event(await _get_event_or_404(event_id, geoCell))


@router.get("/{event_id}/reports", response_model=list[ReportResponse])
async def list_event_reports(event_id: str, user_id: CurrentUserId, geoCell: str | None = None):
    """Segnalazioni individuali associate a un Event, dalla più recente."""
    await _get_event_or_404(event_id, geoCell)
    try:
        reports = await get_event_reports(event_id)
    except Exception:
        raise _server_error("Errore durante il recupero delle segnalazioni dell'evento")
    return [ReportResponse.from_report(r, user_id) for r in reports]
