import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import monitoring

SECRET = "userId=segreto"


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    app = FastAPI()
    monitoring.setup_monitoring(app)

    @app.get("/boom")
    def boom():
        try:
            raise ValueError(SECRET)
        except Exception:
            raise HTTPException(status_code=500, detail="Errore generico")

    @app.get("/health")
    def health():
        return {}

    return app


def test_app_logs_at_info_but_not_azure_sdk(app):
    assert logging.getLogger("app.database.cosmos.metrics").isEnabledFor(logging.INFO)
    assert not logging.getLogger("azure.core").isEnabledFor(logging.INFO)


def test_server_error_cause_is_logged_without_its_message(app, caplog):
    response = TestClient(app).get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Errore generico"}
    assert "GET /boom -> 500 | ValueError" in caplog.text
    assert SECRET not in caplog.text


def test_application_insights_options_protect_privacy(app, monkeypatch):
    """Con la connection string: niente probe, niente query string, niente SDK Azure."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    options = {}
    instrument_app = FastAPIInstrumentor.instrument_app
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "test")
    monkeypatch.setattr(
        "azure.monitor.opentelemetry.configure_azure_monitor", lambda **kw: options.update(kw)
    )
    monkeypatch.setattr(
        FastAPIInstrumentor,
        "instrument_app",
        staticmethod(lambda app, **kw: instrument_app(app, tracer_provider=provider, **kw)),
    )
    monitoring.setup_monitoring(app)

    client = TestClient(app)
    client.get("/health")
    client.get("/boom?latitude=40.85&longitude=14.27", headers={"Cookie": "streetsignal_user=abc"})

    assert options["instrumentation_options"]["azure_sdk"] == {"enabled": False}
    (span,) = exporter.get_finished_spans()
    assert span.name == "GET /boom"
    assert "40.85" not in str(dict(span.attributes))
    assert "abc" not in str(dict(span.attributes))
