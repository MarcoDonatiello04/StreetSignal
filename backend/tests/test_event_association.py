import asyncio
import math

import pytest
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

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
        self.etag_conflicts = 0
        self._version = 0

    def _stamp(self, doc):
        self._version += 1
        doc["_etag"] = f'"{self._version}"'
        return doc

    def _check(self, op, container):
        if (op, container) in self.fail:
            raise RuntimeError(f"guasto simulato: {op} {container}")

    async def create_item(self, item, container_name="reports", partition_key_field="geoCell"):
        self._check("create", container_name)
        key = (item[PK_FIELD[container_name]], item["id"])
        if key in self.data[container_name]:
            raise CosmosResourceExistsError(message="Conflict")
        self.data[container_name][key] = self._stamp(dict(item))
        return dict(self.data[container_name][key])

    async def get_item(self, item_id, partition_key, container_name="reports"):
        doc = self.data[container_name].get((partition_key, item_id))
        if doc is None:
            raise CosmosResourceNotFoundError(message="Not found")
        snapshot = dict(doc)
        await asyncio.sleep(0)  # lascia interlacciare richieste concorrenti
        return snapshot

    async def replace_item(self, item, etag, container_name="reports", partition_key_field="geoCell"):
        self._check("replace", container_name)
        key = (item[PK_FIELD[container_name]], item["id"])
        current = self.data[container_name].get(key)
        if current is None:
            raise CosmosResourceNotFoundError(message="Not found")
        if current["_etag"] != etag:
            self.etag_conflicts += 1
            raise CosmosAccessConditionFailedError(message="Precondition failed")
        self.data[container_name][key] = self._stamp(dict(item))
        return dict(self.data[container_name][key])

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
    for name in ("get_items_by_geocells", "get_item", "replace_item"):
        monkeypatch.setattr(events_service, name, getattr(fake, name))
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
    assert event["latitudeSum"] == LAT and event["longitudeSum"] == LON
    assert event["severity"] == "high"
    assert event["firstReportedAt"] == event["lastReportedAt"]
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
    # La posizione rappresentativa è la media delle due segnalazioni
    second_lat, _ = offset(LAT, LON, north_m=10)
    assert event["location"]["coordinates"] == pytest.approx([LON, (LAT + second_lat) / 2])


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
    db.fail.add(("replace", "events"))
    with pytest.raises(RuntimeError):
        submit(*offset(LAT, LON, east_m=5), user="bob")
    assert [r["id"] for r in db.reports()] == [first.id]
    assert list(db.data["participants"]) == [(first.eventId, "alice")]
    [event] = db.events()
    assert event["reportCount"] == 1 and event["uniqueReporterCount"] == 1


def test_mean_uses_original_coordinates_not_mean_of_means(db):
    points = [
        (LAT, LON),
        offset(LAT, LON, north_m=12),
        offset(LAT, LON, east_m=12),
    ]
    for i, p in enumerate(points):
        submit(*p, user=f"u{i}", severity=["low", "high", "medium"][i])
    [event] = db.events()
    exact = [sum(p[1] for p in points) / 3, sum(p[0] for p in points) / 3]
    assert event["location"]["coordinates"] == pytest.approx(exact, abs=1e-12)
    assert event["latitudeSum"] == pytest.approx(sum(p[0] for p in points))
    assert event["longitudeSum"] == pytest.approx(sum(p[1] for p in points))
    # La media "a cascata" ((A+B)/2 + C)/2 darebbe un risultato diverso
    cascade_lat = ((points[0][0] + points[1][0]) / 2 + points[2][0]) / 2
    assert cascade_lat != pytest.approx(exact[1], abs=1e-9)
    # Regola severity: la più alta ricevuta resta
    assert event["severity"] == "high"
    assert event["lastReportedAt"] >= event["firstReportedAt"]
    assert event["updatedAt"] >= event["createdAt"]


def test_concurrent_updates_do_not_overwrite_each_other(db):
    submit(LAT, LON, user="alice")

    async def both():
        data = [
            ReportCreate(
                eventType="accident",
                severity="high",
                location=GeoJSONPoint(coordinates=(lon, lat)),
            )
            for lat, lon in (offset(LAT, LON, north_m=5), offset(LAT, LON, east_m=5))
        ]
        return await asyncio.gather(
            assoc.submit_report(data[0], "bob"), assoc.submit_report(data[1], "carol")
        )

    r1, r2 = asyncio.run(both())
    [event] = db.events()
    assert r1.eventId == r2.eventId == event["id"]
    # Le due richieste hanno letto lo stesso ETag: una ha ricevuto 412 e ha riprovato
    assert db.etag_conflicts >= 1
    assert event["reportCount"] == 3 and event["uniqueReporterCount"] == 3
    assert event["status"] == "confirmed"
    assert event["latitudeSum"] == pytest.approx(sum(r["location"]["coordinates"][1] for r in db.reports()))


def test_too_many_etag_conflicts_roll_back_the_report(db, monkeypatch):
    first = submit(LAT, LON, user="alice")
    async def always_conflict(item, etag, **kwargs):
        db.etag_conflicts += 1
        raise CosmosAccessConditionFailedError(message="Precondition failed")

    monkeypatch.setattr(events_service, "replace_item", always_conflict)
    with pytest.raises(events_service.EventUpdateConflictError):
        submit(*offset(LAT, LON, east_m=5), user="bob")
    assert db.etag_conflicts == events_service.EVENT_UPDATE_MAX_ATTEMPTS
    assert [r["id"] for r in db.reports()] == [first.id]


def test_recalculate_event_rebuilds_from_valid_reports(db, monkeypatch):
    a = submit(LAT, LON, user="alice", severity="low")
    submit(*offset(LAT, LON, north_m=10), user="bob", severity="high")
    c = submit(*offset(LAT, LON, east_m=10), user="bob", severity="medium")
    [event] = db.events()
    assert event["reportCount"] == 3 and event["uniqueReporterCount"] == 2

    # Il Report "high" scade (TTL): somme e contatori salvati sono ora incoerenti
    del db.data["reports"][next(k for k, v in db.data["reports"].items() if v["severity"] == "high")]

    async def fake_query_items(query, parameters=None, container_name="reports", **kw):
        event_id = parameters[0]["value"]
        return [dict(d) for d in db.data[container_name].values() if d.get("eventId") == event_id]

    monkeypatch.setattr(events_service, "query_items", fake_query_items)
    rebuilt = asyncio.run(events_service.recalculate_event(event["id"], event["geoCell"]))

    c_lon, c_lat = c.location.coordinates
    assert rebuilt.reportCount == 2 and rebuilt.uniqueReporterCount == 2
    assert rebuilt.location.coordinates == pytest.approx(((LON + c_lon) / 2, (LAT + c_lat) / 2))
    assert rebuilt.severity == "medium"
    assert rebuilt.status == "pending"
    [saved] = db.events()
    assert saved["reportCount"] == 2 and saved["location"]["coordinates"] == pytest.approx(list(rebuilt.location.coordinates))
    assert rebuilt.firstReportedAt == a.createdAt and rebuilt.lastReportedAt == c.createdAt


def test_recalculate_event_without_reports_changes_nothing(db, monkeypatch):
    submit(LAT, LON)
    [event] = db.events()
    db.data["reports"].clear()

    async def no_reports(*args, **kwargs):
        return []

    monkeypatch.setattr(events_service, "query_items", no_reports)
    assert asyncio.run(events_service.recalculate_event(event["id"], event["geoCell"])) is None
    assert db.events() == [event]


# --- Utenti distinti (EventParticipants) --------------------------------------


def participants_of(db, event_id):
    return sorted(uid for (eid, uid) in db.data["participants"] if eid == event_id)


def test_participants_first_user(db):
    report = submit(LAT, LON, user="alice")
    [event] = db.events()
    assert event["uniqueReporterCount"] == 1 and event["status"] == "pending"
    doc = db.data["participants"][(report.eventId, "alice")]
    assert doc["id"] == "alice" and doc["eventId"] == report.eventId


def test_participants_second_user(db):
    first = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    [event] = db.events()
    assert event["uniqueReporterCount"] == 2 and event["status"] == "pending"
    assert participants_of(db, first.eventId) == ["alice", "bob"]


def test_participants_third_user_confirms(db):
    first = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    [event] = db.events()
    assert event["status"] == "pending"
    submit(*offset(LAT, LON, north_m=5), user="carol")
    [event] = db.events()
    assert event["uniqueReporterCount"] == 3 and event["status"] == "confirmed"
    assert participants_of(db, first.eventId) == ["alice", "bob", "carol"]


def test_participants_same_user_many_reports_is_idempotent(db):
    first = submit(LAT, LON, user="alice")
    for meters in (3, 6, 9):
        submit(*offset(LAT, LON, east_m=meters), user="alice")
    [event] = db.events()
    assert event["reportCount"] == 4
    assert event["uniqueReporterCount"] == 1 and event["status"] == "pending"
    assert participants_of(db, first.eventId) == ["alice"]


def test_participants_concurrent_requests_same_user(db):
    first = submit(LAT, LON, user="alice")

    async def same_user_twice():
        data = [
            ReportCreate(
                eventType="accident",
                severity="high",
                location=GeoJSONPoint(coordinates=(lon, lat)),
            )
            for lat, lon in (offset(LAT, LON, north_m=4), offset(LAT, LON, east_m=4))
        ]
        return await asyncio.gather(
            assoc.submit_report(data[0], "bob"), assoc.submit_report(data[1], "bob")
        )

    asyncio.run(same_user_twice())
    [event] = db.events()
    assert event["reportCount"] == 3
    assert event["uniqueReporterCount"] == 2 and event["status"] == "pending"
    assert participants_of(db, first.eventId) == ["alice", "bob"]
    assert db.etag_conflicts >= 1  # le due scritture si sono contese l'Event


def test_participants_counter_update_failure_does_not_confirm(db):
    first = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    db.fail.add(("replace", "events"))
    with pytest.raises(RuntimeError):
        submit(*offset(LAT, LON, north_m=5), user="carol")
    [event] = db.events()
    # Il contatore non è stato aggiornato: l'Event non risulta confermato
    assert event["uniqueReporterCount"] == 2 and event["status"] == "pending"
    assert event["reportCount"] == 2 and len(db.reports()) == 2
    assert participants_of(db, first.eventId) == ["alice", "bob"]


def test_participants_recovery_after_partial_update(db):
    first = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    # Aggiornamento dell'Event e compensazione falliscono: resta il partecipante di carol
    db.fail.update({("replace", "events"), ("delete", "participants")})
    with pytest.raises(RuntimeError):
        submit(*offset(LAT, LON, north_m=5), user="carol")
    assert participants_of(db, first.eventId) == ["alice", "bob", "carol"]
    [event] = db.events()
    assert event["uniqueReporterCount"] == 2 and event["status"] == "pending"

    # Al Report successivo carol riceve 409 sul partecipante ma viene comunque conteggiata,
    # perché l'Event non la elenca ancora tra gli utenti conteggiati
    db.fail.clear()
    submit(*offset(LAT, LON, north_m=6), user="carol")
    [event] = db.events()
    assert event["uniqueReporterCount"] == 3 and event["status"] == "confirmed"
    assert event["reportCount"] == 3
