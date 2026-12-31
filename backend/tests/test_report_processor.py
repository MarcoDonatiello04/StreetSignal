import asyncio
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import TTL_BY_EVENT
from app.schemas.report import QueuedReport
from app.services import event_association_service as assoc
from app.services.reports_service import compute_geo_cell
from tests.test_event_association import LAT, LON, db, submit  # noqa: F401  db è una fixture

FUNCTIONS = Path(__file__).resolve().parents[2] / "functions"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def queued(report_id="r1", user="alice", age_s=0, lat=LAT, event_type="accident"):
    return QueuedReport(
        reportId=report_id,
        userId=user,
        createdAt=datetime.now(timezone.utc) - timedelta(seconds=age_s),
        report={
            "eventType": event_type,
            "severity": "high",
            "location": {"type": "Point", "coordinates": [LON, lat]},
        },
    )


def process(message):
    asyncio.run(assoc.process_queued_report(message))


# --- Salvataggio ed eventi --------------------------------------------------


def test_queued_report_keeps_its_id_date_and_remaining_life(db):
    message = queued(age_s=300)
    process(message)
    (report,), (event,) = db.reports(), db.events()
    assert report["id"] == "r1" and event["reportIds"] == ["r1"]
    assert datetime.fromisoformat(report["createdAt"]) == message.createdAt
    # Cinque minuti in coda non allungano la vita sulla mappa
    assert TTL_BY_EVENT["accident"] - 302 <= report["ttl"] <= TTL_BY_EVENT["accident"] - 299
    assert event["ttl"] == report["ttl"]


def test_same_message_twice_is_saved_once(db):
    message = queued()
    process(message)
    process(queued("r2", "bob"))
    process(message)
    (event,) = db.events()
    assert event["reportIds"] == ["r1", "r2"] and event["reportCount"] == 2
    assert len(db.reports()) == 2


def test_expired_report_is_not_saved(db):
    process(queued(age_s=TTL_BY_EVENT["accident"] + 1))
    assert not db.reports() and not db.events()


def test_retry_reuses_the_event_left_by_an_interrupted_attempt(db, monkeypatch):
    message = queued()
    create = assoc.create_item

    async def crash_on_report(item, container_name="reports", **kwargs):
        if container_name == "reports":
            raise asyncio.CancelledError  # processo fermato: nessuna compensazione
        return await create(item, container_name=container_name, **kwargs)

    monkeypatch.setattr(assoc, "create_item", crash_on_report)
    with pytest.raises(asyncio.CancelledError):
        process(message)
    assert len(db.events()) == 1 and not db.reports()

    monkeypatch.setattr(assoc, "create_item", create)
    process(message)
    (event,), (report,) = db.events(), db.reports()
    assert report["eventId"] == event["id"] and event["reportIds"] == ["r1"]


def test_retry_adds_the_report_to_an_event_that_missed_it(db, monkeypatch):
    process(queued())
    message = queued("r2", "bob")
    update = assoc.update_event_with_report

    async def crash(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(assoc, "update_event_with_report", crash)
    with pytest.raises(asyncio.CancelledError):
        process(message)
    assert db.events()[0]["reportCount"] == 1 and len(db.reports()) == 2

    monkeypatch.setattr(assoc, "update_event_with_report", update)
    process(message)
    (event,) = db.events()
    assert sorted(event["reportIds"]) == ["r1", "r2"] and event["uniqueReporterCount"] == 2


def test_report_without_event_is_saved_again(db):
    process(queued())
    db.data["events"].clear()
    process(queued())
    (event,), (report,) = db.events(), db.reports()
    assert report["eventId"] == event["id"]


def test_overlapping_run_does_not_undo_the_one_that_succeeded(db, monkeypatch):
    message = queued()
    process(message)

    async def not_found_yet(*args, **kwargs):
        return []

    # La seconda esecuzione ha cercato la segnalazione prima che la prima la salvasse
    monkeypatch.setattr(assoc, "query_items", not_found_yet)
    monkeypatch.setattr(assoc, "find_candidate_events", not_found_yet)
    with pytest.raises(assoc.CosmosResourceExistsError):
        process(message)
    assert len(db.events()) == len(db.reports()) == len(db.data["participants"]) == 1


def test_withdrawn_report_does_not_come_back(db):
    message = queued()
    process(message)
    asyncio.run(assoc.withdraw_report("r1", "alice"))
    process(message)
    assert not db.events() and db.reports()[0]["withdrawnAt"] is not None


def test_older_report_arriving_later_moves_the_first_date_back(db):
    submit(LAT, LON, user="bob")
    message = queued(age_s=60)
    process(message)
    (event,) = db.events()
    assert event["reportCount"] == 2
    assert datetime.fromisoformat(event["firstReportedAt"]) == message.createdAt
    assert datetime.fromisoformat(event["lastReportedAt"]) > message.createdAt


# --- Function: esito del messaggio ------------------------------------------


@pytest.fixture
def function_app(monkeypatch):
    pytest.importorskip("azurefunctions.extensions.bindings.servicebus")
    module = load(FUNCTIONS / "report_processor" / "function_app.py")
    monkeypatch.setattr(module.cosmos, "client", object())
    module.waits = []

    async def fake_sleep(seconds):
        module.waits.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", fake_sleep)
    return module


class FakeActions:
    def __init__(self):
        self.dead = []

    def deadletter(self, message, deadletter_reason, deadletter_error_description):
        self.dead.append((deadletter_reason, deadletter_error_description))


def message_with(body: bytes, delivery_count=1):
    return SimpleNamespace(body=[body], message_id="m1", delivery_count=delivery_count)


@pytest.mark.parametrize("body", [
    b"non json",
    b"\xff\xfe",
    b"{}",
    json.dumps({"reportId": "r", "userId": "segreto", "createdAt": "2026-01-01T00:00:00Z",
                "report": {"eventType": "segreto"}}).encode(),
])
def test_invalid_message_goes_to_the_dead_letter_without_user_data(function_app, caplog, body):
    actions = FakeActions()
    asyncio.run(function_app.handle_message(message_with(body), actions))
    ((reason, description),) = actions.dead
    assert reason == "InvalidReport" and description
    assert "segreto" not in description and "segreto" not in caplog.text
    assert function_app.waits == []


def test_valid_message_is_completed(function_app, monkeypatch):
    seen, actions = [], FakeActions()

    async def fake_process(report):
        seen.append(report.reportId)

    monkeypatch.setattr(function_app, "process_queued_report", fake_process)
    asyncio.run(function_app.handle_message(message_with(queued().model_dump_json().encode()), actions))
    assert seen == ["r1"] and actions.dead == []


def test_temporary_error_waits_longer_each_time_then_returns_the_message(function_app, monkeypatch):
    async def broken(report):
        raise ConnectionError("cosmos")

    monkeypatch.setattr(function_app, "process_queued_report", broken)
    body, actions = queued().model_dump_json().encode(), FakeActions()
    for attempt in range(1, 6):
        with pytest.raises(ConnectionError):
            asyncio.run(function_app.handle_message(message_with(body, attempt), actions))
    # Al quinto fallimento è la coda a spostarlo: aspettare non servirebbe
    assert function_app.waits == [15, 30, 60, 120] and actions.dead == []


def test_waits_fit_in_the_host_limits(function_app):
    host = json.loads((FUNCTIONS / "report_processor" / "host.json").read_text())

    def seconds(value):
        h, m, s = map(int, value.split(":"))
        return h * 3600 + m * 60 + s

    assert max(function_app.RETRY_DELAYS_S) < seconds(host["functionTimeout"])
    # Il rinnovo parte quando si prende la zona: deve bastare per più segnalazioni che falliscono
    renewal = seconds(host["extensions"]["serviceBus"]["maxAutoLockRenewalDuration"])
    assert sum(function_app.RETRY_DELAYS_S) * 3 < renewal


# --- Recupero dalla dead-letter ---------------------------------------------


def test_replay_sends_only_the_chosen_reports_with_a_new_message_id():
    replay = load(FUNCTIONS / "replay_dead_letter.py")

    def dead(report_id):
        return SimpleNamespace(
            body=[queued(report_id).model_dump_json().encode()], content_type="application/json",
            subject="ReportCreated", message_id=report_id, correlation_id=report_id,
            session_id=compute_geo_cell(LON, LAT),
        )

    class Receiver:
        pages, completed, abandoned = [[dead("a"), dead("b")], [dead("c")]], [], []

        def receive_messages(self, *args, **kwargs):
            return self.pages.pop(0) if self.pages else []

        def complete_message(self, m):
            self.completed.append(m.correlation_id)

        def abandon_message(self, m):
            self.abandoned.append(m.correlation_id)

    sent = []

    def send(m):
        sent.append(m)
        Receiver.pages.append([dead("b")])  # causa non corretta: torna subito nella dead-letter

    receiver, sender = Receiver(), SimpleNamespace(send_messages=send)
    assert replay.replay(receiver, sender, {"b"}) == 1
    assert receiver.completed == ["b"] and receiver.abandoned == ["a", "c", "b"]
    (copy,) = sent
    assert copy.message_id != "b" and copy.correlation_id == "b"
    assert copy.session_id == compute_geo_cell(LON, LAT)
    assert QueuedReport.model_validate_json(b"".join(copy.body)).reportId == "b"
