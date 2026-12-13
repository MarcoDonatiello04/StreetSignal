from datetime import datetime, timezone
from uuid import uuid4

from app.database.cosmos_operations import query_items
from app.schemas.report import Report, ReportCreate


TTL_BY_EVENT = {
    "free_flow": 900,
    "slow_traffic": 1800,
    "traffic_jam": 2700,
    "accident": 7200,
    "roadworks": 86400,
    "road_closed": 21600,
    "vehicle_stopped": 3600,
    "weather": 1800,
}

def create_report(data: ReportCreate) -> Report:
    return Report(
        **data.model_dump(),
        id=str(uuid4()),
        UserId="TODO",
        geoCell="TODO",
        createdAt=datetime.now(timezone.utc),
        ttl=TTL_BY_EVENT[data.eventType],
        status="active",
        isVerified=False
    )


async def get_reports() -> list[Report]:
    items = await query_items("SELECT * FROM c")
    return [
        Report.model_validate(
            {k: v for k, v in item.items() if not k.startswith("_")}
        )
        for item in items
    ]
