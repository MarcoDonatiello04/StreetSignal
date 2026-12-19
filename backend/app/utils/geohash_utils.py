import math

import pygeohash

EARTH_RADIUS_M = 6_371_000.0


def encode_geohash(latitude: float, longitude: float, precision: int) -> str:
    """Calcola il Geohash di un punto. Attenzione all'ordine: latitudine, poi longitudine."""
    return pygeohash.encode(latitude, longitude, precision=precision)


def get_neighbor_geohashes(geohash: str, include_self: bool = True) -> list[str]:
    """Restituisce la cella (se richiesta) e le sue celle adiacenti.

    Gestisce antimeridiano e poli: vicino ai poli le adiacenti possono essere meno di 8.
    """
    neighbors = pygeohash.get_neighbors(geohash)
    cells = [geohash, *neighbors] if include_self else neighbors
    return list(dict.fromkeys(cells))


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


def get_search_geohashes(
    latitude: float,
    longitude: float,
    radius_m: float,
    precision: int,
) -> list[str]:
    """Celle da interrogare per trovare tutto ciò che dista al più radius_m dal punto.

    Parte dalla cella del punto e dalle sue 8 adiacenti, così un oggetto appena oltre
    il bordo della cella non viene perso; aggiunge le celle di copertura del raggio
    per i casi in cui le adiacenti non bastano (raggio grande, latitudini estreme).
    Il Geohash restringe soltanto la ricerca: l'appartenenza si decide con la distanza.
    """
    center = encode_geohash(latitude, longitude, precision)
    cells = get_neighbor_geohashes(center) + get_covering_geohashes(
        latitude, longitude, radius_m, precision
    )
    return list(dict.fromkeys(cells))
