from fastapi import APIRouter, HTTPException, status

from app.database.cosmos_operations import create_item
from app.schemas.report import Report, ReportCreate
from app.services.reports_service import create_report, get_reports

router = APIRouter(
    prefix="/reports",
    tags=["Reports"]
)


@router.post("", response_model=Report, status_code=status.HTTP_201_CREATED)
async def add_report(data: ReportCreate):
    report = create_report(data)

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
    try:
        return await get_reports()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Errore durante il recupero dei report da Cosmos DB"
        )
