import asyncio
import os

import pytest

from app.database import cosmos
from app.database.cosmos import close_cosmos, connect_to_cosmos, get_container
from app.main import health_db


@pytest.mark.parametrize("reachable", [True, False])
def test_connects_with_entra_id_and_closes_everything(monkeypatch, reachable):
    """Cosmos riceve la credenziale Entra ID, chiusa anche se la connessione fallisce."""
    closed = []

    class FakeCredential:
        async def close(self):
            closed.append("credential")

    class FakeClient:
        def __init__(self, url, credential):
            assert isinstance(credential, FakeCredential)

        def get_database_client(self, name):
            return self

        def get_container_client(self, name):
            return self

        async def read(self):
            if not reachable:
                raise RuntimeError("403")

        async def close(self):
            closed.append("client")

    monkeypatch.setattr(cosmos, "DefaultAzureCredential", FakeCredential)
    monkeypatch.setattr(cosmos, "CosmosClient", FakeClient)

    async def _run():
        if reachable:
            await connect_to_cosmos()
            assert closed == []
            await close_cosmos()
        else:
            with pytest.raises(RuntimeError):
                await connect_to_cosmos()

    asyncio.run(_run())
    assert closed == ["client", "credential"]
    assert cosmos.client is None and cosmos.credential is None


@pytest.mark.skipif(
    os.getenv("RUN_COSMOS_INTEGRATION_TESTS") != "1",
    reason="Set RUN_COSMOS_INTEGRATION_TESTS=1 to run Cosmos DB integration tests.",
)
def test_cosmos_connection_and_health_db():
    """Verifica connessione a Cosmos DB ed endpoint dedicato /health/db."""
    async def _run():
        await connect_to_cosmos()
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
