from app.core.config import EVENT_AGGREGATION_DISTANCE_M, GEOCELL_PRECISION
from app.database.cosmos_operations import get_items_by_geocells
from app.schemas.event import Event
from app.schemas.report import EventType
from app.utils.geohash_utils import get_search_geohashes, haversine_distance_m


def filter_events_by_distance(
    events: list[Event],
    latitude: float,
    longitude: float,
    max_distance_m: float,
) -> list[tuple[Event, float]]:
    """Tiene gli Event entro max_distance_m dal punto, ordinati dal più vicino.

    Restituisce coppie (evento, distanza in metri) calcolate sulle coordinate effettive.
    """
    candidates: list[tuple[Event, float]] = []
    for event in events:
        event_lon, event_lat = event.location.coordinates  # GeoJSON: [lon, lat]
        distance = haversine_distance_m(latitude, longitude, event_lat, event_lon)
        if distance <= max_distance_m:
            candidates.append((event, distance))
    candidates.sort(key=lambda pair: pair[1])
    return candidates


async def find_candidate_events(
    longitude: float,
    latitude: float,
    event_type: EventType,
    max_distance_m: float = EVENT_AGGREGATION_DISTANCE_M,
) -> list[tuple[Event, float]]:
    """Trova tutti gli Event dello stesso tipo entro max_distance_m da una nuova segnalazione.

    Interroga la cella della segnalazione e quelle adiacenti (una query single-partition
    per cella, filtrata per eventType lato Cosmos) e decide con la distanza Haversine.
    """
    geocells = get_search_geohashes(latitude, longitude, max_distance_m, GEOCELL_PRECISION)
    items = await get_items_by_geocells(
        geocells,
        query="SELECT * FROM c WHERE c.eventType = @eventType",
        parameters=[{"name": "@eventType", "value": event_type}],
        container_name="events",
    )
    events = [Event.model_validate(item) for item in items]
    return filter_events_by_distance(events, latitude, longitude, max_distance_m)
