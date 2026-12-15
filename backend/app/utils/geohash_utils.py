import math

import pygeohash

EARTH_RADIUS_M = 6_371_000.0


def haversine_distance_m(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Calcola la distanza in metri tra due punti geografici (formula di Haversine)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_M * c


def get_covering_geohashes(
    latitude: float,
    longitude: float,
    radius_m: float,
    precision: int,
) -> list[str]:
    """Restituisce tutte le celle Geohash necessarie a coprire il raggio indicato."""
    cells = pygeohash.geohashes_in_radius(
        latitude=latitude,
        longitude=longitude,
        radius_m=radius_m,
        precision=precision,
    )
    return list(dict.fromkeys(cells))
