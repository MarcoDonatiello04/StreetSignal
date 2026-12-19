import pytest
from pydantic import ValidationError

from app.schemas.event import CONFIRMATION_THRESHOLD, Event, EventParticipant

EVENT = {
    "id": "event-1",
    "geoCell": "sr60ks",
    "eventType": "accident",
    "severity": "high",
    "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
    "reportCount": 1,
    "uniqueReporterCount": 1,
    "firstReportedAt": "2026-12-13T10:00:00Z",
    "lastReportedAt": "2026-12-13T10:00:00Z",
    "createdAt": "2026-12-13T10:00:00Z",
    "updatedAt": "2026-12-13T10:00:00Z",
    "ttl": 7200,
}


def test_event_starts_pending_and_confirms_at_threshold():
    assert CONFIRMATION_THRESHOLD == 3
    assert Event.model_validate(EVENT).status == "pending"
    two = Event.model_validate({**EVENT, "reportCount": 5, "uniqueReporterCount": 2})
    assert two.status == "pending"
    three = Event.model_validate({**EVENT, "reportCount": 3, "uniqueReporterCount": 3})
    assert three.status == "confirmed"
    # Lo stato viene salvato su Cosmos e uno "status" incoerente letto dal DB non vince
    assert three.model_dump(mode="json")["status"] == "confirmed"
    assert Event.model_validate({**EVENT, "status": "confirmed"}).status == "pending"


def test_event_keeps_geojson_order_and_rejects_bad_counters():
    event = Event.model_validate({**EVENT, "_rid": "abc"})
    assert event.location.coordinates == (14.2681, 40.8518)
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "reportCount": 1, "uniqueReporterCount": 2})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "reportCount": 0, "uniqueReporterCount": 0})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "lastReportedAt": "2026-12-13T09:00:00Z"})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "location": {"type": "Point", "coordinates": [14.2, 95.0]}})


def test_participant_id_is_user_id_within_event():
    p = EventParticipant(
        eventId="event-1",
        userId="user-1",
        firstReportedAt="2026-12-13T10:00:00Z",
        lastReportedAt="2026-12-13T10:00:00Z",
        ttl=7200,
    )
    dumped = p.model_dump(mode="json")
    assert dumped["id"] == "user-1" and dumped["eventId"] == "event-1"
    # Caratteri non ammessi in un id Cosmos DB
    for bad in ("", "a/b", "a?b", "a#b", "a\\b"):
        with pytest.raises(ValidationError):
            EventParticipant(**{**dumped, "userId": bad})
