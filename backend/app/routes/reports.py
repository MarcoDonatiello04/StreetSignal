
import logging
from fastapi import APIRouter, status

from app.schemas.report import Report, ReportCreate, ReportResponse
from app.services.reports_service import (
    create_report,
    get_reports
)

logger = logging.getLogger("uvicorn.error")

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


@router.post(
    "",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED
)
def add_report(data: ReportCreate):
    report = create_report(data)
    logger.info(
        "Segnalazione ricevuta: id=%s category=%s lat=%s lon=%s",
        report.id,
        report.category,
        report.latitude,
        report.longitude,
    )
    return ReportResponse(
        message="Segnalazione ricevuta con successo",
        report=report,
    )


@router.get("", response_model=list[Report])
def list_reports():
    return get_reports()
