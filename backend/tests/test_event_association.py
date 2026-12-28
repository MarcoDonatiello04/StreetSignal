import asyncio
import math

import pytest
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from app.core.config import AGGREGATION_DISTANCE_BY_EVENT, GEOCELL_PRECISION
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

    async def delete_item(self, item_id, partition_key, container_name="reports", etag=None):
        self._check("delete", container_name)
        current = self.data[container_name].get((partition_key, item_id))
        if current is None:
            raise CosmosResourceNotFoundError(message="Not found")
        if etag is not None and current["_etag"] != etag:
            self.etag_conflicts += 1
            raise CosmosAccessConditionFailedError(message="Precondition failed")
        del self.data[container_name][(partition_key, item_id)]

    async def query_items(self, query, parameters=None, container_name="reports", **kwargs):
        params = {p["name"]: p["value"] for p in parameters or []}
        docs = list(self.data[container_name].values())
        if "@eventId" in params:
            docs = [d for d in docs if d.get("eventId") == params["@eventId"]]
        if "@eventIds" in params:
            docs = [d for d in docs if d.get("eventId") in params["@eventIds"]]
        if "@status" in params:
            docs = [d for d in docs if d.get("status") == params["@status"]]
        if "@id" in params:
            docs = [d for d in docs if d.get("id") == params["@id"]]
        return [dict(d) for d in docs]

    async def query_page(self, query, parameters=None, *, container_name="reports", max_item_count, continuation_token=None):
        return await self.query_items(query, parameters, container_name=container_name), None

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
        if "@status" in params:
            items = [d for d in items if d.get("status") == params["@status"]]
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
    for name in ("create_item", "delete_item", "patch_item", "query_items", "replace_item"):
        monkeypatch.setattr(assoc, name, getattr(fake, name))
    for name in ("get_items_by_geocells", "get_item", "replace_item", "delete_item", "query_items", "query_page"):
        monkeypatch.setattr(events_service, name, getattr(fake, name))
    return fake


def submit(lat, lon, user="u1", event_type="accident", severity="high"):
    data = ReportCreate(
        eventType=event_type,
        severity=severity,
        location=GeoJSONPoint(coordinates=(lon, lat)),
    )
    return asyncio.run(assoc.submit_report(data, user))


@pytest.mark.parametrize("event_type, distance", AGGREGATION_DISTANCE_BY_EVENT.items())
def test_each_type_aggregates_within_its_own_distance(db, event_type, distance):
    first = submit(LAT, LON, user="alice", event_type=event_type)
    inside = submit(*offset(LAT, LON, east_m=distance - 1), user="bob", event_type=event_type)
    outside = submit(*offset(LAT, LON, east_m=-2), user="carol", event_type=event_type)
    assert inside.eventId == first.eventId
    # A 2 m dalla prima ma oltre la distanza dalla seconda: resta la regola anti-catena
    assert outside.eventId != first.eventId


def test_nearby_finds_event_whose_first_report_is_in_a_far_cell(db):
    import geohash2

    # Il primo Report, a 5 m dal bordo est della cella, fissa la geoCell; la media si sposta 249 m a est
    c_lat, c_lon, _, lon_err = geohash2.decode_exactly(encode_geohash(LAT, LON, GEOCELL_PRECISION))
    start = offset(c_lat, c_lon + lon_err, east_m=-5)
    first = submit(*start, user="alice", event_type="weather")
    submit(*offset(*start, east_m=498), user="bob", event_type="weather")
    for metres in range(1000, 5250, 50):  # utente a est, con l'Event sempre entro il raggio
        user = offset(*start, east_m=metres)
        found = asyncio.run(events_service.get_nearby_events(*user, metres - 248))
        assert [e.id for e in found] == [first.eventId]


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
    # Due Event a 110 m l'uno dall'altro (quindi separati), a 60 m e 50 m dal nuovo punto
    far = submit(*offset(LAT, LON, north_m=60), user="alice")
    near = submit(*offset(LAT, LON, north_m=-50), user="bob")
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
    other = submit(*offset(LAT, LON, east_m=AGGREGATION_DISTANCE_BY_EVENT["accident"] + 5))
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
    b = submit(*offset(LAT, LON, east_m=80), user="bob")
    assert b.eventId == a.eventId
    # C dista 80 m da B ma 160 m da A: non può entrare nell'Event
    c = submit(*offset(LAT, LON, east_m=160), user="carol")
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

    rebuilt = asyncio.run(events_service.recalculate_event(event["id"], event["geoCell"]))

    c_lon, c_lat = c.location.coordinates
    assert rebuilt.reportCount == 2 and rebuilt.uniqueReporterCount == 2
    assert rebuilt.location.coordinates == pytest.approx(((LON + c_lon) / 2, (LAT + c_lat) / 2))
    assert rebuilt.severity == "medium"
    assert rebuilt.status == "pending"
    [saved] = db.events()
    assert saved["reportCount"] == 2 and saved["location"]["coordinates"] == pytest.approx(list(rebuilt.location.coordinates))
    assert rebuilt.firstReportedAt == a.createdAt and rebuilt.lastReportedAt == c.createdAt


def test_recalculate_event_without_reports_deletes_it(db):
    # Es. Event rimasto orfano perché la compensazione è fallita: il ricalcolo lo rimuove
    submit(LAT, LON)
    [event] = db.events()
    db.data["reports"].clear()
    assert asyncio.run(events_service.recalculate_event(event["id"], event["geoCell"])) is None
    assert db.events() == []
    # Idempotente: un secondo ricalcolo su un Event già rimosso non fallisce
    assert asyncio.run(events_service.recalculate_event(event["id"], event["geoCell"])) is None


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



# --- Coerenza generale e ritiro delle segnalazioni ----------------------------


def assert_consistent(db):
    """Ogni Report attivo punta a un Event esistente e ogni Event rispecchia i suoi Report."""
    events = {e["id"]: e for e in db.events()}
    active = [r for r in db.reports() if not r.get("withdrawnAt")]
    for r in active:
        assert r["eventId"] in events, f"Report {r['id']} senza Event"
    for event_id, e in events.items():
        mine = [r for r in active if r["eventId"] == event_id]
        assert e["reportCount"] == len(mine)
        assert sorted(e["reportIds"]) == sorted(r["id"] for r in mine)
        assert sorted(e["countedUserIds"]) == sorted({r["userId"] for r in mine})
        assert e["latitudeSum"] == pytest.approx(sum(r["location"]["coordinates"][1] for r in mine))
        assert e["status"] == ("confirmed" if len(e["countedUserIds"]) >= 3 else "pending")


def withdraw(report_id, user):
    return asyncio.run(assoc.withdraw_report(report_id, user))


def test_concurrent_first_reports_always_point_to_existing_events(db):
    async def both():
        data = ReportCreate(
            eventType="accident", severity="high", location=GeoJSONPoint(coordinates=(LON, LAT))
        )
        return await asyncio.gather(
            assoc.submit_report(data, "alice"), assoc.submit_report(data, "bob")
        )

    r1, r2 = asyncio.run(both())
    # Limite noto: due primi Report simultanei possono creare due Event, ma mai Report orfani
    assert {r1.eventId, r2.eventId} <= {e["id"] for e in db.events()}
    assert_consistent(db)


def test_withdraw_updates_counts_mean_and_confirmation(db):
    a = submit(LAT, LON, user="alice")
    b = submit(*offset(LAT, LON, north_m=10), user="bob")
    c = submit(*offset(LAT, LON, east_m=10), user="carol")
    [event] = db.events()
    assert event["status"] == "confirmed"

    withdrawn = withdraw(c.id, "carol")
    assert withdrawn.withdrawnAt is not None
    [event] = db.events()
    assert event["reportCount"] == 2 and event["uniqueReporterCount"] == 2
    assert event["status"] == "pending"
    b_lon, b_lat = b.location.coordinates
    assert event["location"]["coordinates"] == pytest.approx([(LON + b_lon) / 2, (LAT + b_lat) / 2])
    assert_consistent(db)
    assert a.eventId == event["id"]


def test_withdrawn_report_no_longer_blocks_or_joins_aggregation(db):
    a = submit(LAT, LON, user="alice")
    b = submit(*offset(LAT, LON, east_m=80), user="bob")
    assert b.eventId == a.eventId
    # Con A attivo, C (160 m da A) non può entrare; ritirato A, C dista 80 m da B ed entra
    withdraw(a.id, "alice")
    c = submit(*offset(LAT, LON, east_m=160), user="carol")
    assert c.eventId == a.eventId
    assert_consistent(db)


def test_withdraw_one_of_two_reports_of_same_user_keeps_user_counted(db):
    a1 = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="alice")
    submit(*offset(LAT, LON, north_m=5), user="bob")
    withdraw(a1.id, "alice")
    [event] = db.events()
    assert event["reportCount"] == 2 and sorted(event["countedUserIds"]) == ["alice", "bob"]
    assert_consistent(db)


def test_withdraw_last_report_removes_event(db):
    a = submit(LAT, LON, user="alice")
    withdraw(a.id, "alice")
    assert db.events() == []
    # Il documento resta per storico, marcato come ritirato
    assert db.reports()[0]["withdrawnAt"]


def test_withdraw_only_by_author_and_existing_report(db):
    a = submit(LAT, LON, user="alice")
    with pytest.raises(assoc.ReportOwnershipError):
        withdraw(a.id, "mallory")
    with pytest.raises(assoc.ReportNotFoundError):
        withdraw("missing", "alice")
    assert db.reports()[0].get("withdrawnAt") is None


def test_withdraw_is_idempotent_and_recovers_after_failed_recalculation(db):
    submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    c = submit(*offset(LAT, LON, north_m=5), user="carol")
    db.fail.add(("replace", "events"))
    with pytest.raises(RuntimeError):
        withdraw(c.id, "carol")
    # Report già ritirato ma Event non riallineato: stato incoerente ma recuperabile
    [event] = db.events()
    assert event["status"] == "confirmed"
    db.fail.clear()
    withdraw(c.id, "carol")
    withdraw(c.id, "carol")
    [event] = db.events()
    assert event["status"] == "pending" and event["reportCount"] == 2
    assert_consistent(db)


def test_recalculation_does_not_lose_concurrent_association(db):
    a = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, east_m=5), user="bob")
    c = submit(*offset(LAT, LON, north_m=5), user="carol")

    async def withdraw_and_attach():
        data = ReportCreate(
            eventType="accident", severity="low",
            location=GeoJSONPoint(coordinates=offset(LAT, LON, east_m=-5)[::-1]),
        )
        return await asyncio.gather(
            assoc.withdraw_report(c.id, "carol"), assoc.submit_report(data, "dave")
        )

    _, d = asyncio.run(withdraw_and_attach())
    assert d.eventId == a.eventId
    [event] = db.events()
    assert event["reportCount"] == 3
    assert sorted(event["countedUserIds"]) == ["alice", "bob", "dave"]
    assert_consistent(db)


def test_full_scenario_stays_consistent(db):
    ids = []
    for i, (n, e) in enumerate([(0, 0), (5, 0), (0, 5), (200, 0), (205, 0), (0, 400)]):
        ids.append(submit(*offset(LAT, LON, north_m=n, east_m=e), user=f"u{i % 4}"))
    submit(*offset(LAT, LON, east_m=3), user="u0", event_type="roadworks")
    withdraw(ids[1].id, "u1")
    assert len(db.events()) == 4
    assert_consistent(db)


# --- Scadenza e prolungamento della validità ------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402

ACCIDENT_TTL = timedelta(hours=2)


def backdate(db, report_id, hours):
    """Sposta indietro nel tempo un Report e l'Event che lo contiene."""
    [rkey] = [k for k, v in db.data["reports"].items() if v["id"] == report_id]
    created = datetime.now(timezone.utc) - timedelta(hours=hours)
    db.data["reports"][rkey]["createdAt"] = created.isoformat()
    [event] = db.events()
    stored = db.data["events"][(event["geoCell"], event["id"])]
    stored["firstReportedAt"] = min(stored["firstReportedAt"], created.isoformat())
    return created


def expire(db, report_id):
    """Cosmos non restituisce più i documenti scaduti per TTL."""
    del db.data["reports"][next(k for k, v in db.data["reports"].items() if v["id"] == report_id)]


def event_with_one_expired_report(db, recent_users=("u2",)):
    """Event con un Report scaduto (u1, 3 ore fa) e Report validi di 1 ora fa.

    Restituisce i Report validi e l'istante (retrodatato) della loro creazione.
    """
    old = submit(LAT, LON, user="u1")
    recent = [submit(*offset(LAT, LON, north_m=5), user=u) for u in recent_users]
    backdate(db, old.id, hours=3)
    for r in recent:
        created = backdate(db, r.id, hours=1)
    [event] = db.events()
    db.data["events"][(event["geoCell"], event["id"])]["lastReportedAt"] = created.isoformat()
    expire(db, old.id)
    return recent, created


def test_event_expires_with_its_latest_report_and_new_reports_extend_it(db):
    first = submit(LAT, LON, user="u1")
    [event] = db.events()
    assert datetime.fromisoformat(event["expiresAt"]) == first.createdAt + ACCIDENT_TTL
    assert event["ttl"] == 7200

    backdate(db, first.id, hours=1)
    second = submit(*offset(LAT, LON, north_m=5), user="u2")
    [event] = db.events()
    # La nuova segnalazione sposta la scadenza a 2 ore da adesso
    assert datetime.fromisoformat(event["expiresAt"]) == second.createdAt + ACCIDENT_TTL
    assert 7190 <= event["ttl"] <= 7200


def test_new_report_on_event_with_expired_reports_does_not_count_them(db):
    [recent], _ = event_with_one_expired_report(db)
    newest = submit(*offset(LAT, LON, east_m=5), user="u3")
    [event] = db.events()
    # Senza ricalcolo sarebbero 3 utenti (confermato) contando anche il Report scaduto di u1
    assert sorted(event["reportIds"]) == sorted([newest.id, recent.id])
    assert event["uniqueReporterCount"] == 2 and event["status"] == "pending"
    assert datetime.fromisoformat(event["expiresAt"]) == newest.createdAt + ACCIDENT_TTL


def read_everywhere(event_id, geo_cell, status=None):
    """Lo stesso Event visto da lista, ricerca nelle vicinanze e dettaglio."""
    page, _ = asyncio.run(events_service.get_events_page(status=status))
    nearby = asyncio.run(events_service.get_nearby_events(LAT, LON, 1000, status=status))
    detail = asyncio.run(events_service.get_event_by_id(event_id, geo_cell))
    return page, nearby, detail


def test_reading_events_recalculates_expired_reports_without_writing(db):
    [recent], created = event_with_one_expired_report(db)
    [before] = [dict(e) for e in db.events()]
    page, nearby, detail = read_everywhere(before["id"], before["geoCell"])
    assert page == nearby == [detail]
    assert detail.reportIds == [recent.id] and detail.uniqueReporterCount == 1
    assert detail.firstReportedAt == created
    assert db.events() == [before]  # stesso contenuto e stesso _etag: nessuna scrittura


def test_reading_hides_events_without_valid_reports_without_deleting_them(db):
    only = submit(LAT, LON)
    backdate(db, only.id, hours=3)
    expire(db, only.id)
    [before] = [dict(e) for e in db.events()]
    assert read_everywhere(before["id"], before["geoCell"]) == ([], [], None)
    assert db.events() == [before]


def test_status_filter_uses_the_recalculated_status(db):
    event_with_one_expired_report(db, recent_users=("u2", "u3"))
    [stored] = db.events()
    assert stored["status"] == "confirmed"  # salvato contando anche u1, ormai scaduto
    page, nearby, detail = read_everywhere(stored["id"], stored["geoCell"], "confirmed")
    assert page == nearby == [] and detail.status == "pending"
    page, nearby, _ = read_everywhere(stored["id"], stored["geoCell"], "pending")
    assert [e.id for e in page] == [e.id for e in nearby] == [stored["id"]]


def test_reading_survives_a_failed_recalculation(db, monkeypatch):
    event_with_one_expired_report(db)

    async def broken(*args, **kwargs):
        raise RuntimeError("429 da Cosmos")

    monkeypatch.setattr(events_service, "query_items", broken)
    [event] = asyncio.run(events_service.get_events_page())[0]
    assert event.reportCount == 2  # valori salvati, in attesa della prossima lettura


def test_withdrawing_realigns_the_saved_event(db):
    recent, created = event_with_one_expired_report(db, recent_users=("u2", "u3"))
    withdraw(recent[0].id, "u2")
    [saved] = db.events()
    assert saved["reportIds"] == [recent[1].id]
    # Il TTL del documento è il tempo rimasto fino alla scadenza (circa 1 ora), non 2 ore da adesso
    assert 3590 <= saved["ttl"] <= 3600


def test_withdrawing_the_last_valid_report_deletes_an_event_with_expired_ones(db):
    [recent], _ = event_with_one_expired_report(db)
    withdraw(recent.id, "u2")
    assert db.events() == []


def test_withdraw_logs_outcome_metric_without_user(db, caplog):
    a = submit(LAT, LON, user="alice")
    submit(*offset(LAT, LON, north_m=5), user="bob")
    with caplog.at_level("INFO", logger=assoc.logger.name):
        withdraw(a.id, "alice")
    [line] = [r.getMessage() for r in caplog.records if "[Metriche] Ritiro" in r.getMessage()]
    assert "evento: aggiornato" in line and "segnalazioni rimaste: 1" in line and "utenti: 1" in line
    assert "alice" not in line and "bob" not in line
