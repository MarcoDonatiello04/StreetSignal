import asyncio
import math
from typing import get_args

import geohash2
import pytest

from app.core.config import AGGREGATION_DISTANCE_BY_EVENT, GEOCELL_PRECISION
from app.services import events_service
from app.services.events_service import filter_events_by_distance, find_candidate_events
from app.schemas.event import Event
from app.schemas.report import EventType
from app.utils.geohash_utils import (
    encode_geohash,
    get_neighbor_geohashes,
    get_search_geohashes,
    haversine_distance_m,
)

NAPOLI_LAT, NAPOLI_LON = 40.8518, 14.2681
METERS_PER_DEG_LAT = 111_195.0  # 2*pi*R/360 con R = 6 371 km


def _offset(lat, lon, north_m=0.0, east_m=0.0):
    """Sposta un punto di alcuni metri verso nord/est (approssimazione locale)."""
    d_lat = north_m / METERS_PER_DEG_LAT
    d_lon = east_m / (METERS_PER_DEG_LAT * math.cos(math.radians(lat)))
    return lat + d_lat, lon + d_lon


def _event(event_id, lat, lon, event_type="accident"):
    return Event.model_validate({
        "id": event_id,
        "geoCell": encode_geohash(lat, lon, GEOCELL_PRECISION),
        "eventType": event_type,
        "severity": "high",
        "latitudeSum": lat,
        "longitudeSum": lon,
        "reportIds": ["r1"],
        "countedUserIds": ["u1"],
        "firstReportedAt": "2026-12-13T10:00:00Z",
        "lastReportedAt": "2026-12-13T10:00:00Z",
        "createdAt": "2026-12-13T10:00:00Z",
        "updatedAt": "2026-12-13T10:00:00Z",
        "ttl": 7200,
    })


def test_config_defaults():
    assert set(AGGREGATION_DISTANCE_BY_EVENT) == set(get_args(EventType))
    assert GEOCELL_PRECISION == 6


def test_encode_geohash_known_values_and_lat_lon_order():
    assert encode_geohash(NAPOLI_LAT, NAPOLI_LON, 7) == "sr60ksv"
    assert encode_geohash(NAPOLI_LAT, NAPOLI_LON, 6) == geohash2.encode(NAPOLI_LAT, NAPOLI_LON, precision=6)
    # Invertire lat/lon porta in un punto completamente diverso
    assert encode_geohash(NAPOLI_LON, NAPOLI_LAT, 6) != encode_geohash(NAPOLI_LAT, NAPOLI_LON, 6)
    assert encode_geohash(57.64911, 10.40744, 11) == "u4pruydqqvj"


def test_neighbor_geohashes_are_the_8_surrounding_cells():
    center = encode_geohash(NAPOLI_LAT, NAPOLI_LON, 6)
    cells = get_neighbor_geohashes(center)
    assert cells[0] == center and len(cells) == 9 and len(set(cells)) == 9
    assert center not in get_neighbor_geohashes(center, include_self=False)

    c_lat, c_lon, lat_err, lon_err = geohash2.decode_exactly(center)
    for d_lat in (-1, 0, 1):
        for d_lon in (-1, 0, 1):
            # Centro di ogni cella della griglia 3x3
            lat = c_lat + d_lat * 2 * lat_err
            lon = c_lon + d_lon * 2 * lon_err
            assert encode_geohash(lat, lon, 6) in cells


def test_neighbor_geohashes_across_antimeridian():
    east = encode_geohash(0.0, 179.999, 6)
    west = encode_geohash(0.0, -179.999, 6)
    assert west in get_neighbor_geohashes(east)
    assert east in get_neighbor_geohashes(west)


def test_search_geohashes_include_neighbor_cell_near_border():
    # Punto a 10 m dal bordo est della sua cella: un Event a 25 m verso est sta nella cella vicina
    center = encode_geohash(NAPOLI_LAT, NAPOLI_LON, 6)
    c_lat, c_lon, _, lon_err = geohash2.decode_exactly(center)
    border_lon = c_lon + lon_err
    lat, lon = _offset(c_lat, border_lon, east_m=-10)
    ev_lat, ev_lon = _offset(lat, lon, east_m=25)
    assert encode_geohash(ev_lat, ev_lon, 6) != encode_geohash(lat, lon, 6)
    assert encode_geohash(ev_lat, ev_lon, 6) in get_search_geohashes(lat, lon, 30, 6)


def test_search_geohashes_cover_the_widest_aggregation_search():
    # submit_report cerca fino al doppio della distanza: oltre la portata delle 8 celle vicine
    radius = 2 * max(AGGREGATION_DISTANCE_BY_EVENT.values())
    c_lat, c_lon, lat_err, lon_err = geohash2.decode_exactly(encode_geohash(NAPOLI_LAT, NAPOLI_LON, 6))
    for d_lat in (-0.999, 0, 0.999):
        for d_lon in (-0.999, 0, 0.999):
            lat, lon = c_lat + d_lat * lat_err, c_lon + d_lon * lon_err
            cells = set(get_search_geohashes(lat, lon, radius, 6))
            for angle in range(0, 360, 5):
                for r in (0.25, 0.5, 0.75, 0.999):
                    north = radius * r * math.cos(math.radians(angle))
                    east = radius * r * math.sin(math.radians(angle))
                    assert encode_geohash(*_offset(lat, lon, north, east), 6) in cells


def test_search_geohashes_at_high_latitude():
    lat, lon = 89.9, 10.0
    cells = get_search_geohashes(lat, lon, 30, 6)
    assert len(cells) == len(set(cells))
    p_lat, p_lon = _offset(lat, lon, east_m=29)
    assert encode_geohash(p_lat, p_lon, 6) in cells


def test_haversine_distance_known_values():
    assert haversine_distance_m(NAPOLI_LAT, NAPOLI_LON, NAPOLI_LAT, NAPOLI_LON) == 0.0
    # 1 grado di latitudine ~ 111,2 km
    assert haversine_distance_m(0, 0, 1, 0) == pytest.approx(111_195, rel=1e-3)
    # Napoli - Roma (Colosseo) ~ 189 km
    assert haversine_distance_m(NAPOLI_LAT, NAPOLI_LON, 41.8902, 12.4922) == pytest.approx(189_000, rel=0.02)
    # Simmetria e scala dei metri usata dall'aggregazione
    lat, lon = _offset(NAPOLI_LAT, NAPOLI_LON, north_m=30)
    assert haversine_distance_m(NAPOLI_LAT, NAPOLI_LON, lat, lon) == pytest.approx(30, abs=0.1)
    assert haversine_distance_m(lat, lon, NAPOLI_LAT, NAPOLI_LON) == pytest.approx(
        haversine_distance_m(NAPOLI_LAT, NAPOLI_LON, lat, lon)
    )


def test_filter_events_by_distance_keeps_all_within_radius_sorted():
    near = _event("near", *_offset(NAPOLI_LAT, NAPOLI_LON, north_m=10))
    edge = _event("edge", *_offset(NAPOLI_LAT, NAPOLI_LON, east_m=29))
    far = _event("far", *_offset(NAPOLI_LAT, NAPOLI_LON, north_m=31))
    result = filter_events_by_distance([edge, far, near], NAPOLI_LAT, NAPOLI_LON, 30)
    assert [e.id for e, _ in result] == ["near", "edge"]
    assert result[0][1] == pytest.approx(10, abs=0.1)


def test_find_candidate_events_queries_all_cells_and_filters_type(monkeypatch):
    lat, lon = NAPOLI_LAT, NAPOLI_LON
    a = _event("a", *_offset(lat, lon, north_m=5))
    b = _event("b", *_offset(lat, lon, east_m=-20))
    captured = {}

    async def fake_get_items_by_geocells(geocells, *, query, parameters, container_name):
        captured.update(geocells=geocells, query=query, parameters=parameters, container=container_name)
        return [b.model_dump(mode="json"), a.model_dump(mode="json")]

    monkeypatch.setattr(events_service, "get_items_by_geocells", fake_get_items_by_geocells)

    result = asyncio.run(find_candidate_events(lon, lat, "accident", 30))

    assert [e.id for e, _ in result] == ["a", "b"]
    assert captured["container"] == "events"
    assert "c.eventType = @eventType" in captured["query"]
    assert captured["parameters"] == [{"name": "@eventType", "value": "accident"}]
    assert set(get_neighbor_geohashes(encode_geohash(lat, lon, GEOCELL_PRECISION))) <= set(captured["geocells"])
