import logging

from fastapi import APIRouter, HTTPException, status

from app.database.cosmos_operations import create_item
from app.schemas.report import Report, ReportCreate
from app.services.reports_service import create_report, get_reports

logger = logging.getLogger("uvicorn.error")

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


@router.post("", response_model=Report, status_code=status.HTTP_201_CREATED)
async def add_report(data: ReportCreate):
    report = create_report(data)

    try:
        await create_item(report.model_dump(mode="json"))
    except Exception as exc:
        logger.error(
            "Errore durante il salvataggio del report su Cosmos DB: id=%s error_type=%s",
            report.id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il salvataggio del report su Cosmos DB"
        )

    logger.info(
        "Segnalazione salvata: id=%s eventType=%s severity=%s status=%s",
        report.id,
        report.eventType,
        report.severity,
        report.status,
    )
    return report


@router.get("", response_model=list[Report])
def list_reports():
    return get_reports()
