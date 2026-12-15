from datetime import datetime, timezone
from uuid import uuid4

import geohash2

from app.database.cosmos_operations import get_items_by_geocells, query_items
from app.schemas.report import Report, ReportCreate
from app.utils.geohash_utils import get_covering_geohashes, haversine_distance_m


DEFAULT_GEOCELL_PRECISION = 6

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
    """Crea un nuovo oggetto Report completo di ID, geoCell, timestamp UTC e TTL."""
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


def _normalize_cosmos_item(item: dict) -> dict:
    """Rimuove i campi di sistema di Cosmos DB (prefisso '_') e normalizza il campo road."""
    cleaned = {k: v for k, v in item.items() if not k.startswith("_")}
    road = cleaned.get("road")
    if isinstance(road, dict):
        cleaned["road"] = {"name": road.get("name")}
    return cleaned


async def get_reports() -> list[Report]:
    """Recupera tutte le segnalazioni presenti su Cosmos DB e le valida come Report."""
    items = await query_items("SELECT * FROM c")
    return [Report.model_validate(_normalize_cosmos_item(item)) for item in items]


async def get_report_by_id(report_id: str) -> Report | None:
    """Cerca una singola segnalazione su Cosmos DB tramite il suo ID."""
    items = await query_items(
        "SELECT * FROM c WHERE c.id = @id",
        parameters=[{"name": "@id", "value": report_id}],
    )
    if not items:
        return None
    return Report.model_validate(_normalize_cosmos_item(items[0]))


async def get_nearby_reports(
    latitude: float,
    longitude: float,
    radius: float = 1000,
) -> list[Report]:
    """Restituisce le segnalazioni entro il raggio richiesto, ordinate dalla più vicina."""
    # Calcola l'insieme delle celle Geohash che coprono l'area del raggio richiesto
    geocells = get_covering_geohashes(
        latitude=latitude,
        longitude=longitude,
        radius_m=radius,
        precision=DEFAULT_GEOCELL_PRECISION,
    )
    # Interroga Cosmos DB filtrando per le celle interessate
    items = await get_items_by_geocells(geocells)

    nearby: list[tuple[float, Report]] = []
    for item in items:
        report = Report.model_validate(_normalize_cosmos_item(item))
        rep_lon, rep_lat = report.location.coordinates
        # Calcola la distanza effettiva (Haversine) tra utente e segnalazione
        distance = haversine_distance_m(latitude, longitude, rep_lat, rep_lon)
        # Mantiene solo le segnalazioni che rientrano esattamente nel raggio richiesto
        if distance <= radius:
            nearby.append((distance, report))

    nearby.sort(key=lambda pair: pair[0])
    return [report for _, report in nearby]
