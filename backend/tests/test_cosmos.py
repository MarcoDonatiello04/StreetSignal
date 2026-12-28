import asyncio
import os
from types import SimpleNamespace

import pytest
from azure.core.exceptions import ServiceRequestError
from azure.cosmos.exceptions import CosmosHttpResponseError
from azure.identity import CredentialUnavailableError
from fastapi.testclient import TestClient

from app.database import cosmos
from app.database.cosmos import check_cosmos, close_cosmos, get_container, start_cosmos
from app.main import app, health_db
from app.routes import maps


class FakeCredential:
    async def close(self):
        pass


def make_fake_client(created, read_error=None, closed=None):
    """CosmosClient finto: ogni istanza finisce in `created`, ogni operazione solleva `read_error`."""

    class FakeClient:
        def __init__(self, url, credential):
            assert isinstance(credential, FakeCredential)
            created.append(self)

        def get_database_client(self, name):
            return self

        def get_container_client(self, name):
            return self

        async def read(self):
            if read_error:
                raise read_error

        def query_items(self, **kwargs):
            raise read_error

        async def close(self):
            if closed is not None:
                closed.append("client")

    return FakeClient


def test_client_is_created_once_and_closed(monkeypatch):
    created, closed = [], []
    monkeypatch.setattr(cosmos, "DefaultAzureCredential", FakeCredential)
    monkeypatch.setattr(cosmos, "CosmosClient", make_fake_client(created, closed=closed))

    async def _run():
        start_cosmos()
        assert all(await asyncio.gather(*(check_cosmos() for _ in range(10))))
        assert closed == []
        await close_cosmos()

    asyncio.run(_run())
    assert len(created) == 1
    assert closed == ["client"]
    assert cosmos.client is None and cosmos.credential is None


def test_cosmos_outage_stops_only_what_uses_cosmos(monkeypatch, caplog):
    """Avvio, readiness e token della mappa funzionano; il database dà 503 e la causa è nei log."""
    created = []
    monkeypatch.setattr(cosmos, "DefaultAzureCredential", FakeCredential)
    monkeypatch.setattr(
        cosmos, "CosmosClient", make_fake_client(created, ServiceRequestError("irraggiungibile"))
    )

    async def fake_token():
        return SimpleNamespace(token="t", expires_on=1), "client-id"

    monkeypatch.setattr(maps, "get_azure_maps_token", fake_token)

    with TestClient(app) as client:
        assert client.get("/health/readiness").status_code == 200
        assert client.get("/maps/token").status_code == 200
        assert client.get("/health/db").status_code == 503
        for path in ("/events", "/events/e1", "/reports", "/reports/r1"):
            response = client.get(path)
            assert response.status_code == 503, path
            assert response.json() == {"detail": "Database non disponibile, riprova tra poco."}
    assert len(created) == 1
    assert "Cosmos DB non disponibile" in caplog.text and "irraggiungibile" in caplog.text


@pytest.mark.parametrize(
    "error, unavailable",
    [
        (ServiceRequestError("rete"), True),
        (CredentialUnavailableError("nessuna identità"), True),
        (CosmosHttpResponseError(status_code=403, message="ruolo mancante"), True),
        (CosmosHttpResponseError(status_code=429, message="RU esaurite"), True),
        (CosmosHttpResponseError(status_code=503, message="guasto"), True),
        (CosmosHttpResponseError(status_code=400, message="query errata"), False),
        (CosmosHttpResponseError(status_code=404, message="non trovato"), False),
        (ValueError("bug"), False),
    ],
)
def test_which_errors_mean_cosmos_is_unavailable(error, unavailable):
    assert cosmos.is_cosmos_unavailable(error) is unavailable


@pytest.mark.skipif(
    os.getenv("RUN_COSMOS_INTEGRATION_TESTS") != "1",
    reason="Set RUN_COSMOS_INTEGRATION_TESTS=1 to run Cosmos DB integration tests.",
)
def test_cosmos_connection_and_health_db():
    """Verifica connessione a Cosmos DB ed endpoint dedicato /health/db."""
    async def _run():
        start_cosmos()
        try:
            container = get_container()
            assert container is not None
            assert await health_db() == {"status": "Database connection is healthy"}
        finally:
            await close_cosmos()

        with pytest.raises(RuntimeError):
            get_container()

        response = await health_db()
        assert response.status_code == 503

    asyncio.run(_run())
