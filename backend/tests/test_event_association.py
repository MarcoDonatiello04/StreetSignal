import asyncio
import math

import pytest
from azure.cosmos.exceptions import CosmosResourceExistsError, CosmosResourceNotFoundError

from app.core.config import EVENT_AGGREGATION_DISTANCE_M, GEOCELL_PRECISION
from app.schemas.report import GeoJSONPoint, ReportCreate
from app.services import event_association_service as assoc
from app.services import events_service
from app.utils.geohash_utils import encode_geohash

LAT, LON = 40.8518, 14.2681
M_PER_DEG = 111_195.0
PK_FIELD = {"reports": "geoCell", "events": "geoCell", "participants": "eventId"}


def offset(lat, lon, north_m=0.0, east_m=0.0):
    return (
        lat + north_m / M_PER_DEG,
        lon + east_m / (M_PER_DEG * math.cos(math.radians(lat))),
    )


class FakeCosmos:
    """Store in memoria con la stessa interfaccia di cosmos_operations usata dai service."""

    def __init__(self):
        self.data = {name: {} for name in PK_FIELD}
        self.fail = set()  # es. {("create", "reports")}

    def _check(self, op, container):
        if (op, container) in self.fail:
            raise RuntimeError(f"guasto simulato: {op} {container}")

    async def create_item(self, item, container_name="reports", partition_key_field="geoCell"):
        self._check("create", container_name)
        key = (item[PK_FIELD[container_name]], item["id"])
        if key in self.data[container_name]:
            raise CosmosResourceExistsError(message="Conflict")
        self.data[container_name][key] = dict(item)
        return item

    async def delete_item(self, item_id, partition_key, container_name="reports"):
        self._check("delete", container_name)
        if self.data[container_name].pop((partition_key, item_id), None) is None:
            raise CosmosResourceNotFoundError(message="Not found")

    async def patch_item(self, item_id, partition_key, operations, container_name="reports"):
        self._check("patch", container_name)
        doc = self.data[container_name].get((partition_key, item_id))
        if doc is None:
            raise CosmosResourceNotFoundError(message="Not found")
        for op in operations:
            field = op["path"].lstrip("/")
            doc[field] = doc.get(field, 0) + op["value"] if op["op"] == "incr" else op["value"]
        return dict(doc)

    async def get_items_by_geocells(self, geocells, *, query, parameters, container_name):
        params = {p["name"]: p["value"] for p in parameters}
        items = [d for (pk, _), d in self.data[container_name].items() if pk in set(geocells)]
        if "@eventType" in params:
            items = [d for d in items if d.get("eventType") == params["@eventType"]]
        if "@eventIds" in params:
            items = [d for d in items if d.get("eventId") in params["@eventIds"]]
        return [dict(d) for d in items]

    def events(self):
        return list(self.data["events"].values())

    def reports(self):
        return list(self.data["reports"].values())


@pytest.fixture
def db(monkeypatch):
    fake = FakeCosmos()
    for name in ("create_item", "delete_item", "patch_item"):
        monkeypatch.setattr(assoc, name, getattr(fake, name))
    monkeypatch.setattr(events_service, "get_items_by_geocells", fake.get_items_by_geocells)
    return fake


def submit(lat, lon, user="u1", event_type="accident", severity="high"):
    data = ReportCreate(
        eventType=event_type,
        severity=severity,
        location=GeoJSONPoint(coordinates=(lon, lat)),
    )
    return asyncio.run(assoc.submit_report(data, user))


def test_aggregation_radius_comes_from_config():
    assert EVENT_AGGREGATION_DISTANCE_M == 30


def test_first_report_creates_pending_event(db):
    report = submit(LAT, LON, user="alice")
    [event] = db.events()
    assert report.eventId == event["id"]
    assert event["reportCount"] == 1 and event["uniqueReporterCount"] == 1
    assert event["status"] == "pending"
    assert event["location"]["coordinates"] == [LON, LAT]
    assert event["geoCell"] == encode_geohash(LAT, LON, GEOCELL_PRECISION)
    assert (event["id"], "alice") in db.data["participants"]
    assert db.reports()[0]["location"]["coordinates"] == [LON, LAT]


def test_report_is_attached_to_existing_event(db):
    first = submit(LAT, LON, user="alice")
    second = submit(*offset(LAT, LON, north_m=10), user="bob")
    assert second.eventId == first.eventId
    [event] = db.events()
    assert event["reportCount"] == 2 and event["uniqueReporterCount"] == 2
    assert event["status"] == "pending"
    # La posizione rappresentativa resta quella della prima segnalazione
    assert event["location"]["coordinates"] == [LON, LAT]


def test_same_user_counts_once_and_three_users_confirm(db):
    submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="alice")
    [event] = db.events()
    assert event["reportCount"] == 2 and event["uniqueReporterCount"] == 1
    submit(*offset(LAT, LON, east_m=8), user="bob")
    submit(*offset(LAT, LON, north_m=8), user="carol")
    [event] = db.events()
    assert event["reportCount"] == 4 and event["uniqueReporterCount"] == 3
    assert event["status"] == "confirmed"


def test_nearest_compatible_event_is_selected(db):
    # Due Event a 34 m l'uno dall'altro (quindi separati), a 20 m e 14 m dal nuovo punto
    far = submit(*offset(LAT, LON, north_m=20), user="alice")
    near = submit(*offset(LAT, LON, north_m=-14), user="bob")
    assert far.eventId != near.eventId
    report = submit(LAT, LON, user="carol")
    assert report.eventId == near.eventId


def test_events_of_other_type_are_ignored(db):
    accident = submit(LAT, LON, event_type="accident")
    roadworks = submit(*offset(LAT, LON, east_m=5), event_type="roadworks")
    assert roadworks.eventId != accident.eventId
    assert len(db.events()) == 2


def test_events_outside_radius_are_ignored(db):
    first = submit(LAT, LON)
    other = submit(*offset(LAT, LON, east_m=EVENT_AGGREGATION_DISTANCE_M + 5))
    assert other.eventId != first.eventId


def test_event_in_adjacent_cell_is_found(db):
    import geohash2

    c_lat, c_lon, _, lon_err = geohash2.decode_exactly(encode_geohash(LAT, LON, GEOCELL_PRECISION))
    west = offset(c_lat, c_lon + lon_err, east_m=-8)  # 8 m prima del bordo est
    east = offset(c_lat, c_lon + lon_err, east_m=8)   # 8 m oltre, nella cella adiacente
    assert encode_geohash(*west, GEOCELL_PRECISION) != encode_geohash(*east, GEOCELL_PRECISION)

    first = submit(*west, user="alice")
    second = submit(*east, user="bob")
    assert second.eventId == first.eventId
    # Il Report resta nella partizione della propria cella
    assert second.geoCell == encode_geohash(*east, GEOCELL_PRECISION)


def test_no_chain_aggregation(db):
    a = submit(LAT, LON, user="alice")
    b = submit(*offset(LAT, LON, east_m=25), user="bob")
    assert b.eventId == a.eventId
    # C dista 25 m da B ma 50 m da A: non può entrare nell'Event
    c = submit(*offset(LAT, LON, east_m=50), user="carol")
    assert c.eventId != a.eventId
    assert len(db.events()) == 2


def test_select_event_skips_events_without_valid_reports(db):
    submit(LAT, LON)
    [doc] = db.events()
    db.data["reports"].clear()  # i Report dell'Event sono scaduti
    report = submit(LAT, LON)
    assert report.eventId != doc["id"]


def test_report_failure_on_new_event_rolls_back_event_and_participant(db):
    db.fail.add(("create", "reports"))
    with pytest.raises(RuntimeError):
        submit(LAT, LON, user="alice")
    assert db.events() == [] and db.reports() == [] and db.data["participants"] == {}


def test_event_failure_leaves_nothing(db):
    db.fail.add(("create", "events"))
    with pytest.raises(RuntimeError):
        submit(LAT, LON)
    assert db.reports() == [] and db.data["participants"] == {}


def test_counter_update_failure_removes_report(db):
    first = submit(LAT, LON, user="alice")
    db.fail.add(("patch", "events"))
    with pytest.raises(RuntimeError):
        submit(*offset(LAT, LON, east_m=5), user="bob")
    assert [r["id"] for r in db.reports()] == [first.id]
    assert list(db.data["participants"]) == [(first.eventId, "alice")]
    [event] = db.events()
    assert event["reportCount"] == 1 and event["uniqueReporterCount"] == 1
