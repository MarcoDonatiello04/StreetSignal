import asyncio
import math
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import events as events_router
from app.schemas.event import Event
from app.schemas.report import Report
from app.services import events_service
from app.services.reports_service import parse_report_item

LAT, LON = 40.8518, 14.2681
M_PER_DEG = 111_195.0

PUBLIC_FIELDS = {
    "id", "eventType", "severity", "location", "reportCount", "uniqueReporterCount",
    "status", "lastReportedAt", "firstReportedAt", "expiresAt", "createdAt", "updatedAt", "geoCell",
}
# Event recenti: le letture ricalcolano solo gli Event con Report già scaduti
LAST = datetime.now(timezone.utc).replace(microsecond=0)
FIRST = LAST - timedelta(minutes=5)


def offset(north_m=0.0, east_m=0.0):
    return LAT + north_m / M_PER_DEG, LON + east_m / (M_PER_DEG * math.cos(math.radians(LAT)))


def make_event(event_id="e1", lat=LAT, lon=LON, users=("u1",), reports=None, event_type="accident"):
    reports = reports or len(users)
    return Event.model_validate({
        "id": event_id,
        "geoCell": events_service.get_search_geohashes(lat, lon, 1, 6)[0],
        "eventType": event_type,
        "severity": "high",
        "latitudeSum": lat * reports,
        "longitudeSum": lon * reports,
        "reportIds": [f"r{i}" for i in range(reports)],
        "countedUserIds": list(users),
        "firstReportedAt": FIRST,
        "lastReportedAt": LAST,
        "createdAt": FIRST,
        "updatedAt": LAST,
        "ttl": 7200,
    })


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(events_router.router)
    return TestClient(app)


def test_list_events_response_format_hides_internal_fields(client, monkeypatch):
    captured = {}

    async def fake_get_events_page(event_type=None, status=None, *, limit, continuation_token):
        captured.update(event_type=event_type, status=status, limit=limit, token=continuation_token)
        return [make_event(users=("a", "b", "c"), reports=4)], "next"

    monkeypatch.setattr(events_router, "get_events_page", fake_get_events_page)
    res = client.get("/events?eventType=accident&status=confirmed&limit=20&continuationToken=t1")
    assert res.status_code == 200
    page = res.json()
    assert page["continuationToken"] == "next"
    [body] = page["items"]
    assert set(body) == PUBLIC_FIELDS
    assert body["location"] == {"type": "Point", "coordinates": [LON, LAT]}
    assert body["reportCount"] == 4 and body["uniqueReporterCount"] == 3
    assert body["status"] == "confirmed"
    assert datetime.fromisoformat(body["lastReportedAt"]) == LAST
    # accident vale 2 ore dall'ultima segnalazione
    assert datetime.fromisoformat(body["expiresAt"]) == LAST + timedelta(hours=2)
    assert captured == {
        "event_type": "accident", "status": "confirmed", "limit": 20, "token": "t1",
    }


def test_list_events_pagination_validation(client, monkeypatch):
    from app.database.cosmos_operations import InvalidContinuationTokenError

    async def fake_get_events_page(event_type=None, status=None, **kwargs):
        raise InvalidContinuationTokenError()

    monkeypatch.setattr(events_router, "get_events_page", fake_get_events_page)
    assert client.get("/events?continuationToken=bad").status_code == 400
    assert client.get("/events?limit=0").status_code == 422
    assert client.get("/events?limit=101").status_code == 422


@pytest.mark.parametrize(
    "event_type, status, expected",
    [
        (None, None, "SELECT * FROM c ORDER BY c.lastReportedAt DESC"),
        ("accident", None,
         "SELECT * FROM c WHERE c.eventType = @eventType ORDER BY c.eventType DESC, c.lastReportedAt DESC"),
        # "pending" non si filtra nella query: lo stato salvato può essere un "confirmed" vecchio
        (None, "pending", "SELECT * FROM c ORDER BY c.lastReportedAt DESC"),
        (None, "confirmed",
         "SELECT * FROM c WHERE c.status = @status ORDER BY c.status DESC, c.lastReportedAt DESC"),
        ("accident", "confirmed",
         "SELECT * FROM c WHERE c.eventType = @eventType AND c.status = @status "
         "ORDER BY c.eventType DESC, c.status DESC, c.lastReportedAt DESC"),
    ],
)
def test_events_page_query_matches_composite_indexes(event_type, status, expected):
    query, _ = events_service.build_events_page_query(event_type, status)
    assert query == expected


def test_list_events_rejects_invalid_filters(client):
    assert client.get("/events?status=active").status_code == 422
    assert client.get("/events?eventType=meteor").status_code == 422


def test_nearby_events_validation_and_params(client, monkeypatch):
    captured = {}

    async def fake_nearby(**kwargs):
        captured.update(kwargs)
        return [make_event()]

    monkeypatch.setattr(events_router, "get_nearby_events", fake_nearby)
    assert client.get("/events/nearby").status_code == 422
    assert client.get(f"/events/nearby?latitude={LAT}&longitude={LON}&radius=5001").status_code == 422
    res = client.get(f"/events/nearby?latitude={LAT}&longitude={LON}&status=pending")
    assert res.status_code == 200 and len(res.json()) == 1
    assert captured == {
        "latitude": LAT, "longitude": LON, "radius": 1000.0, "event_type": None, "status": "pending",
    }


def test_event_detail_found_and_404(client, monkeypatch):
    async def fake_get(event_id, geo_cell=None):
        return make_event(event_id) if event_id == "e1" else None

    monkeypatch.setattr(events_router, "get_event_by_id", fake_get)
    res = client.get("/events/e1")
    assert res.status_code == 200 and set(res.json()) == PUBLIC_FIELDS
    assert client.get("/events/missing").status_code == 404


def test_event_reports_endpoint(client, monkeypatch):
    report = Report.model_validate({
        "id": "r1", "userId": "u1", "eventId": "e1", "geoCell": "sr60ks",
        "createdAt": "2026-12-13T10:00:00Z", "ttl": 7200,
        "eventType": "accident", "severity": "high",
        "location": {"type": "Point", "coordinates": [LON, LAT]},
    })

    async def fake_get(event_id, geo_cell=None):
        return make_event(event_id) if event_id == "e1" else None

    async def fake_reports(event_id):
        return [report]

    monkeypatch.setattr(events_router, "get_event_by_id", fake_get)
    monkeypatch.setattr(events_router, "get_event_reports", fake_reports)
    res = client.get("/events/e1/reports")
    assert res.status_code == 200
    assert [r["id"] for r in res.json()] == ["r1"]
    assert res.json()[0]["mine"] is False and "userId" not in res.json()[0]
    assert res.json()[0]["location"]["coordinates"] == [LON, LAT]
    assert client.get("/events/missing/reports").status_code == 404


def test_backend_error_returns_500(client, monkeypatch):
    async def boom(**kwargs):
        raise RuntimeError("cosmos down")

    monkeypatch.setattr(events_router, "get_events_page", boom)
    assert client.get("/events").status_code == 500


def test_get_nearby_events_one_per_event_filtered_and_sorted(monkeypatch):
    users = ("a", "b", "c")
    near = make_event("near", *offset(north_m=100), users)
    nearer = make_event("nearer", *offset(east_m=-20), users)
    far = make_event("far", *offset(north_m=1500), users)
    captured = {}

    async def fake_get_items_by_geocells(geocells, *, query, parameters, container_name):
        captured.update(query=query, parameters=parameters, container=container_name)
        return [e.model_dump(mode="json") for e in (near, far, nearer)]

    monkeypatch.setattr(events_service, "get_items_by_geocells", fake_get_items_by_geocells)
    events = asyncio.run(events_service.get_nearby_events(LAT, LON, 1000, "accident", "confirmed"))
    assert [e.id for e in events] == ["nearer", "near"]
    assert captured["container"] == "events"
    assert captured["query"] == "SELECT * FROM c WHERE c.eventType = @eventType AND c.status = @status"
    assert captured["parameters"] == [
        {"name": "@eventType", "value": "accident"},
        {"name": "@status", "value": "confirmed"},
    ]


def test_get_events_without_filters_and_detail_lookup(monkeypatch):
    calls = []

    async def fake_query_items(query, parameters=None, container_name="reports", **kw):
        calls.append((query, parameters, container_name))
        return [make_event("e1").model_dump(mode="json")]

    async def fake_query_page(query, parameters=None, *, container_name, max_item_count, continuation_token=None):
        calls.append((query, parameters, container_name))
        return [make_event("e1").model_dump(mode="json")], None

    monkeypatch.setattr(events_service, "query_items", fake_query_items)
    monkeypatch.setattr(events_service, "query_page", fake_query_page)
    events, token = asyncio.run(events_service.get_events_page())
    assert [e.id for e in events] == ["e1"] and token is None
    assert calls[-1] == ("SELECT * FROM c ORDER BY c.lastReportedAt DESC", [], "events")
    assert asyncio.run(events_service.get_event_by_id("e1")).id == "e1"
    assert calls[-1][1] == [{"name": "@id", "value": "e1"}]


# --- Tipo rimosso: documenti "free_flow" ancora presenti in Cosmos ----------


def test_removed_type_is_rejected_and_old_documents_are_skipped(client, monkeypatch):
    assert client.get("/events?eventType=free_flow").status_code == 422

    pothole = make_event("e1", event_type="pothole")
    assert pothole.expiresAt == LAST + timedelta(days=7)
    docs = [
        {**pothole.model_dump(mode="json"), "id": "old", "eventType": "free_flow"},
        pothole.model_dump(mode="json"),
    ]

    async def fake_page(*args, **kwargs):
        return docs, None

    async def fake_cells(*args, **kwargs):
        return docs

    async def fake_old(*args, **kwargs):
        return docs[0]

    async def fake_query(*args, **kwargs):
        return docs[:1]

    monkeypatch.setattr(events_service, "query_page", fake_page)
    monkeypatch.setattr(events_service, "get_items_by_geocells", fake_cells)
    monkeypatch.setattr(events_service, "get_item", fake_old)
    monkeypatch.setattr(events_service, "query_items", fake_query)

    events, _ = asyncio.run(events_service.get_events_page())
    assert [e.id for e in events] == ["e1"]
    assert [e.id for e in asyncio.run(events_service.get_nearby_events(LAT, LON, 1000))] == ["e1"]
    assert asyncio.run(events_service.get_event_by_id("old", "cell")) is None
    assert asyncio.run(events_service.get_event_by_id("old")) is None
    assert parse_report_item({"id": "r-old", "eventId": "old", "eventType": "free_flow"}) is None
