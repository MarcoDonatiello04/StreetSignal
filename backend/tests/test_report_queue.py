import json
import logging
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from azure.servicebus.exceptions import ServiceBusConnectionError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import TTL_BY_EVENT
from app.routes import reports as reports_router
from app.schemas.report import QueuedReport
from app.services import report_queue
from app.services.reports_service import compute_geo_cell

BODY = {
    "eventType": "accident",
    "severity": "high",
    "description": "Tamponamento",
    "road": {"name": "Via Toledo"},
    "location": {"type": "Point", "coordinates": [14.2681, 40.8518]},
}


class FakeSender:
    def __init__(self):
        self.sent = []
        self.error = None

    async def send_messages(self, message, *, timeout):
        if self.error:
            raise self.error
        self.sent.append(message)


@pytest.fixture
def sender(monkeypatch):
    fake = FakeSender()
    monkeypatch.setattr(report_queue, "_sender", fake)
    monkeypatch.setattr(reports_router, "USE_SERVICE_BUS", True)

    async def no_direct_save(*args):
        raise AssertionError("con la coda attiva il backend non deve scrivere su Cosmos")

    monkeypatch.setattr(reports_router, "submit_report", no_direct_save)
    return fake


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(reports_router.router)
    return TestClient(app, base_url="https://testserver")


def test_post_report_goes_to_the_queue(sender, client):
    res = client.post("/reports", json=BODY)
    assert res.status_code == 202
    assert set(res.json()) == {"reportId"}
    # Il cookie di un nuovo utente deve arrivare anche con la risposta 202
    assert "HttpOnly" in res.headers["set-cookie"]

    (message,) = sender.sent
    body = b"".join(message.body)
    queued = QueuedReport.model_validate_json(body)
    assert message.message_id == message.correlation_id == queued.reportId == res.json()["reportId"]
    assert message.session_id == compute_geo_cell(14.2681, 40.8518)
    assert message.content_type == "application/json" and message.subject == "ReportCreated"
    assert queued.createdAt.utcoffset() is not None and queued.userId
    assert json.loads(body)["report"] == BODY


def test_same_user_gets_a_new_report_id_each_time(sender, client):
    first, second = (client.post("/reports", json=BODY).json()["reportId"] for _ in range(2))
    assert first != second
    users = {QueuedReport.model_validate_json(b"".join(m.body)).userId for m in sender.sent}
    assert len(users) == 1


def test_invalid_report_is_not_queued(sender, client):
    assert client.post("/reports", json={**BODY, "severity": "x"}).status_code == 422
    assert sender.sent == []


@pytest.mark.parametrize("event_type, seconds", TTL_BY_EVENT.items())
def test_message_expires_with_its_report_type(sender, client, event_type, seconds):
    assert client.post("/reports", json={**BODY, "eventType": event_type}).status_code == 202
    assert sender.sent[0].time_to_live == timedelta(seconds=seconds)


def test_queue_failure_returns_503_without_details(sender, client, caplog, monkeypatch):
    monkeypatch.setattr(report_queue, "uuid4", lambda: "id-di-prova")
    caplog.set_level(logging.INFO, logger="app")
    sender.error = ServiceBusConnectionError(message="dettaglio interno")
    res = client.post("/reports", json=BODY)
    assert res.status_code == 503 and "riprova" in res.json()["detail"]
    assert "interno" not in res.text
    # Il reportId permette di seguire la richiesta nei log; il dettaglio dell'errore resta fuori
    assert "id-di-prova non messa in coda: ServiceBusConnectionError" in caplog.text
    assert "interno" not in caplog.text


@pytest.mark.parametrize("env, ok", [
    ({}, True),
    ({"USE_SERVICE_BUS": "true"}, False),
    ({"USE_SERVICE_BUS": "true", "SERVICE_BUS_NAMESPACE": "x.servicebus.windows.net"}, True),
])
def test_queue_is_off_by_default_and_needs_a_namespace(env, ok):
    # Vuote e non assenti: così il file .env locale non le sostituisce
    base = {**os.environ, "USE_SERVICE_BUS": "", "SERVICE_BUS_NAMESPACE": ""}
    res = subprocess.run(
        [sys.executable, "-c", "from app.core.config import USE_SERVICE_BUS; print(USE_SERVICE_BUS)"],
        env={**base, **env}, capture_output=True, text=True,
    )
    assert (res.returncode == 0) is ok
    assert res.stdout.strip() == (str(bool(env)) if ok else "")
