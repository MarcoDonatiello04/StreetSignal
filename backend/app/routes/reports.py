
from fastapi import APIRouter, status

from app.schemas.report import Report, ReportCreate
from app.services.reports_service import (
    create_report,
    get_reports
)

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


@router.post(
    "",
    response_model=Report,
    status_code=status.HTTP_201_CREATED
)
def add_report(data: ReportCreate):
    return create_report(data)


@router.get("", response_model=list[Report])
def list_reports():
    return get_reports()
