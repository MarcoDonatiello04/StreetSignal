from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, status

from app.database.cosmos_operations import create_item
from app.schemas.report import Report, ReportCreate
from app.services.reports_service import (
    create_report,
    get_nearby_reports,
    get_report_by_id,
    get_reports,
)

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


@router.post("", response_model=Report, status_code=status.HTTP_201_CREATED)
async def add_report(data: ReportCreate):
    """Crea una nuova segnalazione e la salva su Cosmos DB."""
    # shortcut: utente fisso e un nuovo Event per ogni Report finché non esistono
    # autenticazione e associazione geografica Report -> Event
    report = create_report(data, user_id="anonymous", event_id=str(uuid4()))

    try:
        await create_item(report.model_dump(mode="json"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il salvataggio del report su Cosmos DB"
        )

    return report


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
