import time
from collections import deque

from fastapi import APIRouter, Header, HTTPException, Query, status

from app.core.config import REPORTS_PER_MINUTE
from app.database.cosmos_operations import InvalidContinuationTokenError
from app.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_CONTINUATION_TOKEN_LENGTH,
    MAX_PAGE_SIZE,
    Page,
)
from app.schemas.report import USER_ID_MAX_LENGTH, USER_ID_PATTERN, Report, ReportCreate
from app.services.event_association_service import (
    ReportNotFoundError,
    ReportOwnershipError,
    submit_report,
    withdraw_report,
)
from app.services.reports_service import (
    get_nearby_reports,
    get_report_by_id,
    get_reports_page,
)

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)

# Istanti delle segnalazioni ammesse nell'ultimo minuto da questa replica, comprese quelle
# poi fallite su Cosmos: anche un tentativo non riuscito consuma RU
_admitted_reports: deque[float] = deque()


def _check_report_limit() -> None:
    """Protegge le RU di Cosmos: oltre REPORTS_PER_MINUTE risponde 429 senza toccare il database.

    shortcut: contatore per replica e comune a tutti gli utenti, quindi uno script può
    esaurirlo; per un limite per utente serve prima l'autenticazione.
    """
    now = time.monotonic()
    while _admitted_reports and now - _admitted_reports[0] >= 60:
        _admitted_reports.popleft()
    if len(_admitted_reports) >= REPORTS_PER_MINUTE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Stanno arrivando troppe segnalazioni, riprova tra un minuto.",
            headers={"Retry-After": "60"},
        )
    _admitted_reports.append(now)


@router.post("", response_model=Report, status_code=status.HTTP_201_CREATED)
async def add_report(
    data: ReportCreate,
    # shortcut: identificativo dichiarato dal client, non autenticato; sostituire con l'utente del token
    user_id: str = Header(
        default="anonymous",
        alias="X-User-Id",
        min_length=1,
        max_length=USER_ID_MAX_LENGTH,
        pattern=USER_ID_PATTERN,
    ),
):
    """Crea una nuova segnalazione, la associa a un Event e la salva su Cosmos DB."""
    _check_report_limit()
    try:
        return await submit_report(data, user_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il salvataggio del report su Cosmos DB"
        )


@router.post("/{report_id}/withdraw", response_model=Report)
async def withdraw(
    report_id: str,
    # shortcut: stessa identità provvisoria di POST /reports, non autenticata
    user_id: str = Header(
        default="anonymous",
        alias="X-User-Id",
        min_length=1,
        max_length=USER_ID_MAX_LENGTH,
        pattern=USER_ID_PATTERN,
    ),
):
    """Ritira una propria segnalazione e ricalcola l'Event associato."""
    try:
        return await withdraw_report(report_id, user_id)
    except ReportNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Segnalazione non trovata")
    except ReportOwnershipError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo l'autore può ritirare la segnalazione",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il ritiro della segnalazione; riprovare per completarlo",
        )


@router.get("", response_model=Page[Report])
async def list_reports(
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    continuationToken: str | None = Query(default=None, max_length=MAX_CONTINUATION_TOKEN_LENGTH),
):
    """Una pagina di segnalazioni attive, dalla più recente."""
    try:
        reports, next_token = await get_reports_page(
            limit=limit, continuation_token=continuationToken
        )
    except InvalidContinuationTokenError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="continuationToken non valido")
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il recupero dei report da Cosmos DB"
        )
    return Page[Report](items=reports, continuationToken=next_token)


@router.get("/nearby", response_model=list[Report])
async def list_nearby_reports(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius: float = Query(default=1000, gt=0, le=5000),
):
    """Restituisce le segnalazioni entro il raggio specificato dalle coordinate utente."""
    try:
        return await get_nearby_reports(
            latitude=latitude,
            longitude=longitude,
            radius=radius,
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il recupero dei report nelle vicinanze da Cosmos DB"
        )


@router.get("/{report_id}", response_model=Report)
async def get_report(report_id: str):
    """Recupera una singola segnalazione tramite ID, restituendo 404 se assente."""
    try:
        report = await get_report_by_id(report_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il recupero del report da Cosmos DB"
        )

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Segnalazione non trovata"
        )

    return report
