import logging
from datetime import datetime, timezone
from uuid import uuid4

from app.database.cosmos_operations import get_items_by_geocells, query_items
from app.schemas.report import Report, ReportCreate
from app.core.config import GEOCELL_PRECISION as DEFAULT_GEOCELL_PRECISION
from app.utils.geohash_utils import (
    encode_geohash,
    get_covering_geohashes,
    haversine_distance_m,
)

logger = logging.getLogger(__name__)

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
    return encode_geohash(latitude, longitude, precision)


# Campi dei Report salvati prima dell'introduzione degli Event, non più presenti nel modello
_LEGACY_REPORT_FIELDS = ("status", "isVerified")


def create_report(data: ReportCreate, user_id: str, event_id: str) -> Report:
    """Crea un nuovo oggetto Report completo di ID, geoCell, timestamp UTC e TTL."""
    longitude, latitude = data.location.coordinates
    return Report(
        **data.model_dump(),
        id=str(uuid4()),
        userId=user_id,
        eventId=event_id,
        geoCell=compute_geo_cell(longitude, latitude),
        createdAt=datetime.now(timezone.utc),
        ttl=TTL_BY_EVENT[data.eventType],
    )


def _normalize_cosmos_item(item: dict) -> dict:
    """Rimuove i campi di sistema di Cosmos DB (prefisso '_'), i campi legacy e normalizza road."""
    cleaned = {
        k: v
        for k, v in item.items()
        if not k.startswith("_") and k not in _LEGACY_REPORT_FIELDS
    }
    if "UserId" in cleaned:
        cleaned.setdefault("userId", cleaned.pop("UserId"))
    road = cleaned.get("road")
    if isinstance(road, dict):
        cleaned["road"] = {"name": road.get("name")}
    return cleaned


def parse_report_item(item: dict) -> Report | None:
    """Valida un documento come Report; i Report legacy senza eventId vengono scartati."""
    cleaned = _normalize_cosmos_item(item)
    if not cleaned.get("eventId"):
        logger.warning("Report %s senza eventId ignorato (documento legacy)", cleaned.get("id"))
        return None
    return Report.model_validate(cleaned)


def parse_active_reports(items: list[dict]) -> list[Report]:
    """Report validi per l'aggregazione: esclude documenti legacy e segnalazioni ritirate."""
    reports = (parse_report_item(item) for item in items)
    return [r for r in reports if r is not None and r.withdrawnAt is None]


async def get_reports() -> list[Report]:
    """Recupera le segnalazioni attive presenti su Cosmos DB."""
    items = await query_items("SELECT * FROM c")
    return parse_active_reports(items)


async def get_report_by_id(report_id: str) -> Report | None:
    """Cerca una singola segnalazione su Cosmos DB tramite il suo ID."""
    items = await query_items(
        "SELECT * FROM c WHERE c.id = @id",
        parameters=[{"name": "@id", "value": report_id}],
    )
    if not items:
        return None
    return parse_report_item(items[0])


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
        report = parse_report_item(item)
        if report is None or report.withdrawnAt is not None:
            continue
        rep_lon, rep_lat = report.location.coordinates
        # Calcola la distanza effettiva (Haversine) tra utente e segnalazione
        distance = haversine_distance_m(latitude, longitude, rep_lat, rep_lon)
        # Mantiene solo le segnalazioni che rientrano esattamente nel raggio richiesto
        if distance <= radius:
            nearby.append((distance, report))

    nearby.sort(key=lambda pair: pair[0])
    return [report for _, report in nearby]
