import logging
import math
from datetime import datetime, timezone
from uuid import uuid4

from app.database.cosmos_operations import get_items_by_geocells, query_items, query_page
from app.schemas.report import Report, ReportCreate
from app.core.config import GEOCELL_PRECISION as DEFAULT_GEOCELL_PRECISION
from app.core.config import TTL_BY_EVENT
from app.utils.geohash_utils import (
    encode_geohash,
    get_covering_geohashes,
    haversine_distance_m,
)

logger = logging.getLogger(__name__)

def compute_geo_cell(
    longitude: float,
    latitude: float,
    precision: int = DEFAULT_GEOCELL_PRECISION) -> str:
    """Calcola la geoCell (geohash) da coordinate GeoJSON [longitudine, latitudine]."""
    return encode_geohash(latitude, longitude, precision)


# Campi non più nel modello ma ancora presenti nei Report già salvati: vanno scartati in lettura
_LEGACY_REPORT_FIELDS = ("status", "isVerified", "photoUrl", "direction")


def create_report(
    data: ReportCreate,
    user_id: str,
    event_id: str,
    report_id: str | None = None,
    created_at: datetime | None = None,
) -> Report:
    """Crea un nuovo oggetto Report completo di ID, geoCell, timestamp UTC e TTL.

    Per una segnalazione arrivata dalla coda, id e data sono quelli del messaggio. Il TTL di
    Cosmos parte dalla scrittura, quindi si toglie il tempo già passato dalla segnalazione.
    """
    now = datetime.now(timezone.utc)
    created_at = created_at or now
    age = (now - created_at).total_seconds()
    longitude, latitude = data.location.coordinates
    return Report(
        **data.model_dump(),
        id=report_id or str(uuid4()),
        userId=user_id,
        eventId=event_id,
        geoCell=compute_geo_cell(longitude, latitude),
        createdAt=created_at,
        ttl=max(1, math.ceil(TTL_BY_EVENT[data.eventType] - age)),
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
    if cleaned.get("eventType") not in TTL_BY_EVENT:
        logger.warning("Report %s di tipo non più supportato ignorato", cleaned.get("id"))
        return None
    return Report.model_validate(cleaned)


def parse_active_reports(items: list[dict]) -> list[Report]:
    """Report validi per l'aggregazione: esclude documenti legacy e segnalazioni ritirate."""
    reports = (parse_report_item(item) for item in items)
    return [r for r in reports if r is not None and r.withdrawnAt is None]


async def get_reports_page(
    *,
    limit: int = 50,
    continuation_token: str | None = None,
) -> tuple[list[Report], str | None]:
    """Una pagina di segnalazioni attive ordinate per createdAt (indice di intervallo su /createdAt).

    Le segnalazioni ritirate e i documenti legacy vengono scartati dopo la lettura, quindi
    una pagina può contenere meno di `limit` elementi.
    shortcut: filtrarle nella query richiederebbe di indicizzare /withdrawnAt; da fare se
    i ritiri diventano frequenti.
    """
    items, next_token = await query_page(
        "SELECT * FROM c ORDER BY c.createdAt DESC",
        max_item_count=limit,
        continuation_token=continuation_token,
    )
    return parse_active_reports(items), next_token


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
