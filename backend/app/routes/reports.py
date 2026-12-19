from fastapi import APIRouter, Header, HTTPException, Query, status

from app.schemas.report import USER_ID_MAX_LENGTH, USER_ID_PATTERN, Report, ReportCreate
from app.services.event_association_service import submit_report
from app.services.reports_service import (
    get_nearby_reports,
    get_report_by_id,
    get_reports,
)

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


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
    try:
        return await submit_report(data, user_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il salvataggio del report su Cosmos DB"
        )


@router.get("", response_model=list[Report])
async def list_reports():
    """Restituisce l'elenco completo delle segnalazioni salvate su Cosmos DB."""
    try:
        return await get_reports()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il recupero dei report da Cosmos DB"
        )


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
