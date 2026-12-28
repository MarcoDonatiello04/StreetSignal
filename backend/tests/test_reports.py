import asyncio
import os
import subprocess
import sys
from collections import deque

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import geohash2
import pytest
from pydantic import ValidationError

from app.core import security
from app.routes import reports as reports_router
from app.routes.reports import get_report
from app.schemas.report import GeoJSONPoint, Report, ReportCreate
from app.services import reports_service
from app.services.reports_service import (
    DEFAULT_GEOCELL_PRECISION,
    _normalize_cosmos_item,
    compute_geo_cell,
    create_report,
    get_nearby_reports,
    get_report_by_id,
)
from app.utils.geohash_utils import (
    get_covering_geohashes,
    haversine_distance_m,
)


def test_compute_geo_cell_uses_lat_lon_order():
    # Napoli: GeoJSON [longitudine, latitudine] = [14.2681, 40.8518]
    expected = geohash2.encode(40.8518, 14.2681, precision=DEFAULT_GEOCELL_PRECISION)
    assert compute_geo_cell(14.2681, 40.8518) == expected
    assert compute_geo_cell(14.2681, 40.8518, precision=7) == "sr60ksv"


def test_create_report_populates_geo_cell():
    payload = ReportCreate(
        eventType="accident",
        severity="high",
        location=GeoJSONPoint(coordinates=[14.2681, 40.8518]),
    )

    report = create_report(payload, user_id="user-1", event_id="event-1")

    expected = geohash2.encode(40.8518, 14.2681, precision=DEFAULT_GEOCELL_PRECISION)
    assert report.geoCell == expected
    assert report.ttl == 7200
    assert report.userId == "user-1"
    assert report.eventId == "event-1"
    assert report.location.coordinates == (14.2681, 40.8518)
    dumped = report.model_dump(mode="json")
    assert "status" not in dumped and "isVerified" not in dumped


def test_report_requires_non_empty_event_id():
    base = {
        "id": "r1",
        "userId": "u1",
        "geoCell": "sr60ks",
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "accident",
        "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }
    with pytest.raises(ValidationError):
        Report.model_validate(base)
    for bad in (None, ""):
        with pytest.raises(ValidationError):
            Report.model_validate({**base, "eventId": bad})
    assert Report.model_validate({**base, "eventId": "e1"}).eventId == "e1"


def test_legacy_report_fields_are_mapped_or_skipped():
    legacy = {
        "id": "old-1",
        "UserId": "TODO",
        "geoCell": "sr60ks",
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "accident",
        "severity": "high",
        "status": "active",
        "isVerified": False,
        "photoUrl": "https://example.com/foto.jpg",
        "direction": "northbound",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }
    # Senza eventId il documento legacy viene scartato invece di far fallire l'endpoint
    assert reports_service.parse_report_item(legacy) is None

    report = reports_service.parse_report_item({**legacy, "eventId": "e1"})
    assert report.userId == "TODO"
    assert "photoUrl" not in report.model_dump() and "direction" not in report.model_dump()


@pytest.mark.parametrize(
    "removed", [{"photoUrl": "https://example.com/foto.jpg"}, {"direction": "northbound"}]
)
def test_report_create_rejects_removed_fields(removed):
    with pytest.raises(ValidationError, match=next(iter(removed))):
        ReportCreate(
            eventType="accident",
            severity="high",
            location=GeoJSONPoint(coordinates=[14.2681, 40.8518]),
            **removed,
        )


def test_normalize_cosmos_item_strips_legacy_road_fields():
    legacy_item = {
        "id": "report-1",
        "userId": "user-1",
        "eventId": "event-1",
        "geoCell": "sr60ksv",
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "accident",
        "severity": "high",
        "road": {
            "name": "Tangenziale di Napoli",
            "section": "Uscita Centro",
            "kilometer": 12.5,
        },
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
        "_rid": "abc",
    }

    report = Report.model_validate(_normalize_cosmos_item(legacy_item))

    assert report.road is not None
    assert report.road.name == "Tangenziale di Napoli"


def test_get_report_by_id_found_and_not_found(monkeypatch):
    sample_item = {
        "id": "report-42",
        "userId": "user-1",
        "eventId": "event-1",
        "geoCell": "sr60ksv",
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "accident",
        "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }

    async def fake_query_items(query, parameters=None):
        report_id = parameters[0]["value"]
        return [sample_item] if report_id == "report-42" else []

    monkeypatch.setattr(reports_service, "query_items", fake_query_items)

    found = asyncio.run(get_report_by_id("report-42"))
    assert found is not None
    assert found.id == "report-42"

    missing = asyncio.run(get_report_by_id("missing-id"))
    assert missing is None


def test_get_report_route_returns_404_when_missing(monkeypatch):
    async def fake_get_report_by_id(report_id: str):
        return None

    monkeypatch.setattr(
        "app.routes.reports.get_report_by_id", fake_get_report_by_id
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(get_report("missing-id", None))

    assert exc_info.value.status_code == 404


def test_geohash_utils_covering_precisions_1km_and_no_duplicates():
    lat, lon = 40.8518, 14.2681
    assert haversine_distance_m(lat, lon, lat, lon) == 0.0

    # Verifica su più precisioni (5, 6, 7) e assenza di duplicati
    for precision in (5, 6, 7):
        cells = get_covering_geohashes(lat, lon, radius_m=1000, precision=precision)
        assert isinstance(cells, list)
        assert len(cells) == len(set(cells))
        assert all(len(c) == precision for c in cells)
        assert geohash2.encode(lat, lon, precision=precision) in cells

    # Punto a ~900m a nord-est: deve essere coperto con radius=1000
    target_lat, target_lon = 40.8580, 14.2750
    dist = haversine_distance_m(lat, lon, target_lat, target_lon)
    assert 800 < dist < 1000

    covering = get_covering_geohashes(
        lat, lon, radius_m=1000, precision=DEFAULT_GEOCELL_PRECISION
    )
    target_cell = geohash2.encode(
        target_lat, target_lon, precision=DEFAULT_GEOCELL_PRECISION
    )
    assert target_cell in covering


def test_covering_geohashes_invalid_inputs():
    with pytest.raises(ValueError):
        get_covering_geohashes(40.8518, 14.2681, radius_m=0, precision=6)
    with pytest.raises(ValueError):
        get_covering_geohashes(91.0, 14.2681, radius_m=1000, precision=6)
    with pytest.raises(ValueError):
        get_covering_geohashes(40.8518, 14.2681, radius_m=1000, precision=0)


def test_get_nearby_reports_filters_by_haversine_and_sorts(monkeypatch):
    origin_lat, origin_lon = 40.8518, 14.2681

    close_item = {
        "id": "close-1",
        "userId": "u1",
        "eventId": "e1",
        "geoCell": compute_geo_cell(14.2690, 40.8520),
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "accident",
        "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2690, 40.8520]},
    }
    near_edge_item = {
        "id": "near-2",
        "userId": "u1",
        "eventId": "e1",
        "geoCell": compute_geo_cell(14.2750, 40.8580),
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "slow_traffic",
        "severity": "medium",
        "location": {"type": "Point", "coordinates": [14.2750, 40.8580]},
    }
    outside_item = {
        "id": "far-3",
        "userId": "u1",
        "eventId": "e1",
        "geoCell": compute_geo_cell(14.2850, 40.8650),
        "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600,
        "eventType": "roadworks",
        "severity": "low",
        "location": {"type": "Point", "coordinates": [14.2850, 40.8650]},
    }

    async def fake_get_items_by_geocells(geocells):
        assert len(geocells) >= 9
        return [near_edge_item, outside_item, close_item]

    monkeypatch.setattr(
        reports_service, "get_items_by_geocells", fake_get_items_by_geocells
    )

    results = asyncio.run(
        get_nearby_reports(latitude=origin_lat, longitude=origin_lon, radius=1000)
    )

    assert [r.id for r in results] == ["close-1", "near-2"]


def test_nearby_route_validation_and_default_radius(monkeypatch):
    captured = {}

    async def fake_get_nearby_reports(latitude: float, longitude: float, radius: float):
        captured["latitude"] = latitude
        captured["longitude"] = longitude
        captured["radius"] = radius
        return []

    monkeypatch.setattr(reports_router, "get_nearby_reports", fake_get_nearby_reports)

    test_app = FastAPI()
    test_app.include_router(reports_router.router)
    client = TestClient(test_app)

    # Parametri obbligatori mancanti -> 422
    assert client.get("/reports/nearby").status_code == 422
    # radius oltre il massimo (5000) -> 422
    assert (
        client.get("/reports/nearby?latitude=40.85&longitude=14.26&radius=5001").status_code
        == 422
    )
    # radius <= 0 -> 422
    assert (
        client.get("/reports/nearby?latitude=40.85&longitude=14.26&radius=0").status_code
        == 422
    )

    # Chiamata valida con radius di default (1000)
    res = client.get("/reports/nearby?latitude=40.8518&longitude=14.2681")
    assert res.status_code == 200
    assert res.json() == []
    assert captured == {"latitude": 40.8518, "longitude": 14.2681, "radius": 1000.0}


def test_covering_geohashes_handles_cell_boundaries_diagonals_and_5km_radius():
    # Punto vicino al bordo nord-est della cella centrale
    center_hash = geohash2.encode(40.8518, 14.2681, precision=DEFAULT_GEOCELL_PRECISION)
    c_lat, c_lon, lat_err, lon_err = geohash2.decode_exactly(center_hash)
    border_lat = c_lat + lat_err * 0.95
    border_lon = c_lon + lon_err * 0.95

    # Punti in celle diagonali e al confine dei 5 km (5000 m)
    covering_5km = get_covering_geohashes(
        border_lat, border_lon, radius_m=5000, precision=DEFAULT_GEOCELL_PRECISION
    )

    # Verifica punti su 8 direzioni (cardinali + diagonali) entro 5 km
    delta_lat = 0.031  # ~3.45 km
    delta_lon = 0.041  # ~3.45 km a lat 40.85 -> diagonale ~4.88 km < 5000 m
    for d_lat in (-delta_lat, 0.0, delta_lat):
        for d_lon in (-delta_lon, 0.0, delta_lon):
            p_lat = border_lat + d_lat
            p_lon = border_lon + d_lon
            dist = haversine_distance_m(border_lat, border_lon, p_lat, p_lon)
            assert dist <= 5000
            cell = geohash2.encode(p_lat, p_lon, precision=DEFAULT_GEOCELL_PRECISION)
            assert cell in covering_5km


def test_covering_geohashes_handles_antimeridian_and_high_latitude():
    # Vicino all'antimeridiano (+179.995): punto a -179.995 (~1.1 km) deve essere coperto
    covering_anti = get_covering_geohashes(
        0.0, 179.995, radius_m=1500, precision=DEFAULT_GEOCELL_PRECISION
    )
    assert len(covering_anti) == len(set(covering_anti))
    west_cell = geohash2.encode(0.0, -179.995, precision=DEFAULT_GEOCELL_PRECISION)
    east_cell = geohash2.encode(0.0, 179.995, precision=DEFAULT_GEOCELL_PRECISION)
    assert west_cell in covering_anti
    assert east_cell in covering_anti

    # Alta latitudine (85.0): verifica copertura di un punto a ~700m in diagonale
    high_lat, high_lon = 85.0, 10.0
    covering_high = get_covering_geohashes(
        high_lat, high_lon, radius_m=1000, precision=DEFAULT_GEOCELL_PRECISION
    )
    assert len(covering_high) == len(set(covering_high))
    diag_lat, diag_lon = 85.0045, 10.045
    assert haversine_distance_m(high_lat, high_lon, diag_lat, diag_lon) < 1000
    diag_cell = geohash2.encode(
        diag_lat, diag_lon, precision=DEFAULT_GEOCELL_PRECISION
    )
    assert diag_cell in covering_high



def signed(user_id):
    """Header con il cookie firmato di un utente, come lo emette il server."""
    return {"Cookie": f"{security.USER_COOKIE}={security._sign(user_id)}"}


def test_post_report_assigns_signed_identity_and_rejects_forged_ones(monkeypatch):
    seen = []

    async def fake_submit_report(data, user_id):
        seen.append(user_id)
        return create_report(data, user_id=user_id, event_id="e1")

    monkeypatch.setattr(reports_router, "submit_report", fake_submit_report)
    test_app = FastAPI()
    test_app.include_router(reports_router.router)
    # https: il cookie Secure viene rimandato solo così
    client = TestClient(test_app, base_url="https://testserver")
    body = {
        "eventType": "accident",
        "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }

    first = client.post("/reports", json=body)
    assert first.status_code == 201 and first.json()["mine"] is True
    assert "userId" not in first.json() and seen[0] not in first.text
    cookie = first.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    # Lo stesso browser resta lo stesso utente, senza un nuovo cookie
    second = client.post("/reports", json=body)
    assert seen[1] == seen[0] and "set-cookie" not in second.headers

    # Id senza firma, con la firma di un altro, modificato o non ASCII: mai l'identità della vittima
    victim, signature = security._sign(seen[0]).split(".")
    client.cookies.clear()
    forged = [victim, f"{victim}.", f"altro.{signature}", f"{victim}.{signature[:-1]}", f"{victim}.é"]
    for value in forged:
        res = client.post(
            "/reports", json=body,
            headers={"Cookie": f"{security.USER_COOKIE}={value}".encode(), "X-User-Id": victim},
        )
        assert res.status_code == 201 and "set-cookie" in res.headers
        client.cookies.clear()
    assert victim not in seen[2:] and len(set(seen)) == 1 + len(forged)
    # eventId è assegnato dal server
    assert client.post("/reports", json={**body, "eventId": "x"}).status_code == 422


def test_reports_expose_mine_instead_of_user_id(monkeypatch):
    report = create_report(
        ReportCreate(eventType="accident", severity="high",
                     location=GeoJSONPoint(coordinates=[14.2681, 40.8518])),
        user_id="owner", event_id="e1",
    )

    async def fake_get(report_id):
        return report

    async def fake_nearby(**kwargs):
        return [report]

    async def fake_page(**kwargs):
        return [report], None

    monkeypatch.setattr(reports_router, "get_report_by_id", fake_get)
    monkeypatch.setattr(reports_router, "get_nearby_reports", fake_nearby)
    monkeypatch.setattr(reports_router, "get_reports_page", fake_page)
    test_app = FastAPI()
    test_app.include_router(reports_router.router)
    client = TestClient(test_app)
    for headers, mine in ((signed("owner"), True), (signed("other"), False), ({}, False)):
        one = client.get("/reports/r1", headers=headers).json()
        nearby = client.get("/reports/nearby?latitude=40.85&longitude=14.26", headers=headers).json()
        page = client.get("/reports", headers=headers).json()["items"]
        for item in (one, *nearby, *page):
            assert item["mine"] is mine and "userId" not in item


@pytest.mark.parametrize("secret", ["", "corta"])
def test_backend_does_not_start_without_a_strong_secret(secret):
    # Impostata anche se vuota: così il file .env locale non la sostituisce
    res = subprocess.run(
        [sys.executable, "-c", "import app.core.config"],
        env={**os.environ, "USER_ID_SECRET": secret}, capture_output=True, text=True,
    )
    assert res.returncode != 0 and "USER_ID_SECRET mancante" in res.stderr


def test_post_report_limit_returns_429_without_saving(monkeypatch):
    saved = []
    clock = [1000.0]

    async def fake_submit_report(data, user_id):
        saved.append(user_id)
        return create_report(data, user_id=user_id, event_id="e1")

    monkeypatch.setattr(reports_router, "submit_report", fake_submit_report)
    monkeypatch.setattr(reports_router, "REPORTS_PER_MINUTE", 2)
    monkeypatch.setattr(reports_router, "_admitted_reports", deque())
    monkeypatch.setattr(reports_router.time, "monotonic", lambda: clock[0])
    test_app = FastAPI()
    test_app.include_router(reports_router.router)
    client = TestClient(test_app)
    body = {
        "eventType": "accident",
        "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }

    def post(user, **extra):
        return client.post("/reports", json={**body, **extra}, headers=signed(user))

    # Una richiesta non valida non consuma posti
    assert post("a", severity="x").status_code == 422
    assert [post(u).status_code for u in "abc"] == [201, 201, 429]
    blocked = post("d")
    assert blocked.headers["Retry-After"] == "60" and "riprova" in blocked.json()["detail"]
    assert saved == ["a", "b"]
    clock[0] += 60
    assert post("c").status_code == 201


def test_road_name_limit_applies_only_to_new_reports():
    def new(name):
        return ReportCreate.model_validate({
            "eventType": "accident", "severity": "high", "road": {"name": name},
            "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
        })

    report = create_report(new("x" * 120), user_id="u1", event_id="e1")
    with pytest.raises(ValidationError):
        new("x" * 121)
    old = {**report.model_dump(mode="json"), "road": {"name": "x" * 300}}
    assert reports_service.parse_report_item(old).road.name == "x" * 300


def test_withdraw_route_maps_errors(monkeypatch):
    from app.services.event_association_service import ReportNotFoundError, ReportOwnershipError

    async def fake_withdraw(report_id, user_id):
        if report_id == "missing":
            raise ReportNotFoundError(report_id)
        if user_id != "owner":
            raise ReportOwnershipError(report_id)
        report = create_report(
            ReportCreate(eventType="accident", severity="high",
                         location=GeoJSONPoint(coordinates=[14.2681, 40.8518])),
            user_id="owner", event_id="e1",
        )
        return report.model_copy(update={"withdrawnAt": report.createdAt})

    monkeypatch.setattr(reports_router, "withdraw_report", fake_withdraw)
    test_app = FastAPI()
    test_app.include_router(reports_router.router)
    client = TestClient(test_app)
    assert client.post("/reports/missing/withdraw", headers=signed("owner")).status_code == 404
    assert client.post("/reports/r1/withdraw", headers=signed("other")).status_code == 403
    assert client.post("/reports/r1/withdraw").status_code == 403
    res = client.post("/reports/r1/withdraw", headers=signed("owner"))
    assert res.status_code == 200 and res.json()["withdrawnAt"]


def test_withdrawn_reports_are_hidden_from_lists(monkeypatch):
    base = {
        "userId": "u1", "eventId": "e1", "geoCell": "sr60ks", "createdAt": "2026-12-13T00:00:00Z",
        "ttl": 3600, "eventType": "accident", "severity": "high",
        "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    }

    calls = []

    async def fake_query_page(query, parameters=None, **kwargs):
        calls.append((query, kwargs))
        docs = [{**base, "id": "active"}, {**base, "id": "gone", "withdrawnAt": "2026-12-13T01:00:00Z"}]
        return docs, "next-token"

    monkeypatch.setattr(reports_service, "query_page", fake_query_page)
    reports, token = asyncio.run(reports_service.get_reports_page(limit=2, continuation_token="t1"))
    assert [r.id for r in reports] == ["active"] and token == "next-token"
    assert calls == [("SELECT * FROM c ORDER BY c.createdAt DESC", {"max_item_count": 2, "continuation_token": "t1"})]


def test_list_reports_is_paginated(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.database.cosmos_operations import InvalidContinuationTokenError
    from app.routes import reports as reports_router

    captured = {}

    async def fake_page(*, limit, continuation_token):
        captured.update(limit=limit, token=continuation_token)
        if continuation_token == "bad":
            raise InvalidContinuationTokenError()
        return [], None

    monkeypatch.setattr(reports_router, "get_reports_page", fake_page)
    app = FastAPI()
    app.include_router(reports_router.router)
    client = TestClient(app)
    res = client.get("/reports?limit=10&continuationToken=abc")
    assert res.status_code == 200 and res.json() == {"items": [], "continuationToken": None}
    assert captured == {"limit": 10, "token": "abc"}
    assert client.get("/reports?continuationToken=bad").status_code == 400
    assert client.get("/reports?limit=0").status_code == 422
    assert client.get("/reports?limit=101").status_code == 422
