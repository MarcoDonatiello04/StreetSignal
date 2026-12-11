
from datetime import datetime, timezone
from uuid import uuid4

from app.schemas.report import Report, ReportCreate


reports = []


def create_report(data: ReportCreate) -> Report:
    report = Report(
        id=str(uuid4()),
        category=data.category,
        latitude=data.latitude,
        longitude=data.longitude,
        description=data.description,
        created_at=datetime.now(timezone.utc)
    )

    reports.append(report)

    return report


def get_reports():
    return reports
