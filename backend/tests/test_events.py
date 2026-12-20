import pytest
from pydantic import ValidationError

from app.schemas.event import CONFIRMATION_THRESHOLD, Event, EventParticipant

EVENT = {
    "id": "event-1",
    "geoCell": "sr60ks",
    "eventType": "accident",
    "severity": "high",
    "latitudeSum": 40.8518,
    "longitudeSum": 14.2681,
    "reportIds": ["r0"],
    "countedUserIds": ["u1"],
    "firstReportedAt": "2026-12-13T10:00:00Z",
    "lastReportedAt": "2026-12-13T10:00:00Z",
    "createdAt": "2026-12-13T10:00:00Z",
    "updatedAt": "2026-12-13T10:00:00Z",
    "ttl": 7200,
}


def test_event_starts_pending_and_confirms_at_threshold():
    assert CONFIRMATION_THRESHOLD == 3
    assert Event.model_validate(EVENT).status == "pending"
    two = Event.model_validate({**EVENT, "reportIds": ["r0", "r1", "r2", "r3", "r4"], "countedUserIds": ["u1", "u2"], "latitudeSum": 5 * 40.8518, "longitudeSum": 5 * 14.2681})
    assert two.status == "pending"
    three = Event.model_validate({**EVENT, "reportIds": ["r0", "r1", "r2"], "countedUserIds": ["u1", "u2", "u3"], "latitudeSum": 3 * 40.8518, "longitudeSum": 3 * 14.2681})
    assert three.status == "confirmed"
    # Lo stato viene salvato su Cosmos e uno "status" incoerente letto dal DB non vince
    assert three.model_dump(mode="json")["status"] == "confirmed"
    assert Event.model_validate({**EVENT, "status": "confirmed"}).status == "pending"
    # Anche uniqueReporterCount è derivato: un valore incoerente letto dal DB non vince
    assert Event.model_validate({**EVENT, "uniqueReporterCount": 9}).uniqueReporterCount == 1


def test_event_keeps_geojson_order_and_rejects_bad_counters():
    event = Event.model_validate({**EVENT, "_rid": "abc", "location": {"type": "Point", "coordinates": [0, 0]}})
    # La posizione salvata è ignorata: si ricalcola dalle somme, in ordine [lon, lat]
    assert event.location.coordinates == (14.2681, 40.8518)
    assert event.model_dump(mode="json")["location"] == {"type": "Point", "coordinates": [14.2681, 40.8518]}
    two = Event.model_validate({**EVENT, "reportIds": ["r0", "r1"], "latitudeSum": 81.0, "longitudeSum": 28.0})
    assert two.location.coordinates == (14.0, 40.5)
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "reportIds": ["r0"], "countedUserIds": ["u1", "u2"]})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "reportIds": ["r0", "r1"], "countedUserIds": ["u1", "u1"]})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "reportIds": [], "countedUserIds": []})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "lastReportedAt": "2026-12-13T09:00:00Z"})
    with pytest.raises(ValidationError):
        Event.model_validate({**EVENT, "latitudeSum": 95.0})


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


def test_severity_rule_keeps_the_highest():
    from app.schemas.event import combine_severity

    assert combine_severity("low", "high") == "high"
    assert combine_severity("high", "low") == "high"
    assert combine_severity("medium", "medium") == "medium"
