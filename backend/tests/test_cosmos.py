import asyncio
import os

import pytest

if os.getenv("RUN_COSMOS_INTEGRATION_TESTS") != "1":
    pytest.skip(
        "Set RUN_COSMOS_INTEGRATION_TESTS=1 to run Cosmos DB integration tests.",
        allow_module_level=True,
    )

from app.database.cosmos import close_cosmos, connect_to_cosmos, get_container
from app.main import health_db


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
