import time
from collections import deque

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.core.config import REPORTS_PER_MINUTE, USE_SERVICE_BUS
from app.core.security import CurrentUserId, NewOrCurrentUserId
from app.database.cosmos_operations import InvalidContinuationTokenError
from app.routes.errors import server_error
from app.schemas.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_CONTINUATION_TOKEN_LENGTH,
    MAX_PAGE_SIZE,
    Page,
)
from app.schemas.report import ReportAccepted, ReportCreate, ReportResponse
from app.services.event_association_service import (
    ReportNotFoundError,
    ReportOwnershipError,
    submit_report,
    withdraw_report,
)
from app.services.report_queue import enqueue_report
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
    esaurirlo; un limite per utente non basta, perché senza login ottenere un nuovo id è gratis.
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


@router.post(
    "",
    response_model=ReportResponse | ReportAccepted,
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_202_ACCEPTED: {"model": ReportAccepted, "description": "In coda"}},
)
async def add_report(
    data: ReportCreate,
    user_id: NewOrCurrentUserId,
    response: Response,
):
    """Crea una nuova segnalazione: la salva subito (201) o la mette in coda (202)."""
    _check_report_limit()
    if USE_SERVICE_BUS:
        try:
            report_id = await enqueue_report(data, user_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Invio della segnalazione non riuscito, riprova tra poco.",
            )
        # Non una JSONResponse: perderebbe il cookie di un nuovo utente
        response.status_code = status.HTTP_202_ACCEPTED
        return ReportAccepted(reportId=report_id)
    try:
        report = await submit_report(data, user_id)
    except Exception as error:
        raise server_error(error, "Errore durante il salvataggio del report su Cosmos DB")
    return ReportResponse.from_report(report, user_id)


@router.post("/{report_id}/withdraw", response_model=ReportResponse)
async def withdraw(
    report_id: str,
    user_id: CurrentUserId,
):
    """Ritira una propria segnalazione e ricalcola l'Event associato."""
    try:
        report = await withdraw_report(report_id, user_id)
    except ReportNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Segnalazione non trovata")
    except ReportOwnershipError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo l'autore può ritirare la segnalazione",
        )
    except Exception as error:
        raise server_error(error, "Errore durante il ritiro della segnalazione; riprovare per completarlo")
    return ReportResponse.from_report(report, user_id)


@router.get("", response_model=Page[ReportResponse])
async def list_reports(
    user_id: CurrentUserId,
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
    except Exception as error:
        raise server_error(error, "Errore durante il recupero dei report da Cosmos DB")
    return Page[ReportResponse](
        items=[ReportResponse.from_report(r, user_id) for r in reports], continuationToken=next_token
    )


@router.get("/nearby", response_model=list[ReportResponse])
async def list_nearby_reports(
    user_id: CurrentUserId,
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius: float = Query(default=1000, gt=0, le=5000),
):
    """Restituisce le segnalazioni entro il raggio specificato dalle coordinate utente."""
    try:
        reports = await get_nearby_reports(
            latitude=latitude,
            longitude=longitude,
            radius=radius,
        )
    except Exception as error:
        raise server_error(error, "Errore durante il recupero dei report nelle vicinanze da Cosmos DB")
    return [ReportResponse.from_report(r, user_id) for r in reports]


@router.get("/{report_id}", response_model=ReportResponse)
async def get_report(report_id: str, user_id: CurrentUserId):
    """Recupera una singola segnalazione tramite ID, restituendo 404 se assente."""
    try:
        report = await get_report_by_id(report_id)
    except Exception as error:
        raise server_error(error, "Errore durante il recupero del report da Cosmos DB")

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Segnalazione non trovata"
        )

    return ReportResponse.from_report(report, user_id)
