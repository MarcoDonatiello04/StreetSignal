from datetime import datetime, timezone
from uuid import uuid4

import geohash2

from app.database.cosmos_operations import query_items
from app.schemas.report import Report, ReportCreate


DEFAULT_GEOCELL_PRECISION = 7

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


def compute_geo_cell(
    longitude: float,
    latitude: float,
    precision: int = DEFAULT_GEOCELL_PRECISION) -> str:
    """Calcola la geoCell (geohash) da coordinate GeoJSON [longitudine, latitudine]."""
    return geohash2.encode(latitude, longitude, precision=precision)


def create_report(data: ReportCreate) -> Report:
    longitude, latitude = data.location.coordinates
    return Report(
        **data.model_dump(),
        id=str(uuid4()),
        UserId="TODO",
        geoCell=compute_geo_cell(longitude, latitude),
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
