import asyncio
import os
from pathlib import Path

import pytest
from aiohttp import web
from azure.core.credentials import AccessToken
from azure.core.exceptions import ClientAuthenticationError
from dotenv import load_dotenv

from app.core import azure_maps_auth
from app.services import maps_service

FAKE_ENV = {
    "MAPS_TENANT_ID": "tenant",
    "MAPS_APP_CLIENT_ID": "app-client",
    "MAPS_APP_CLIENT_SECRET": "secret-value",
    "MAPS_ACCOUNT_CLIENT_ID": "account-client",
}


class FakeCredential:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.scopes = []
        self.closed = False
        self.fail = False
        FakeCredential.instances.append(self)

    async def get_token(self, *scopes):
        self.scopes.append(scopes)
        if self.fail:
            raise ClientAuthenticationError("AADSTS7000215: Invalid client secret provided.")
        return AccessToken("token-value", 9999999999)

    async def close(self):
        self.closed = True


@pytest.fixture
def maps_env(monkeypatch):
    FakeCredential.instances.clear()
    monkeypatch.setattr(azure_maps_auth, "ClientSecretCredential", FakeCredential)
    for name, value in FAKE_ENV.items():
        monkeypatch.setenv(name, value)
    yield
    asyncio.run(azure_maps_auth.close_azure_maps_auth())


def test_not_configured_keeps_backend_running(monkeypatch):
    for name in azure_maps_auth.MAPS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    assert azure_maps_auth.start_azure_maps_auth() is False
    with pytest.raises(azure_maps_auth.AzureMapsNotConfiguredError):
        asyncio.run(azure_maps_auth.get_azure_maps_auth_headers())


def test_partial_configuration_fails_at_startup(maps_env, monkeypatch):
    monkeypatch.delenv("MAPS_APP_CLIENT_SECRET")
    with pytest.raises(azure_maps_auth.AzureMapsNotConfiguredError, match="MAPS_APP_CLIENT_SECRET"):
        azure_maps_auth.start_azure_maps_auth()


def test_headers_use_single_credential_and_maps_scope(maps_env):
    assert azure_maps_auth.start_azure_maps_auth() is True

    async def scenario():
        first = await azure_maps_auth.get_azure_maps_auth_headers()
        second = await azure_maps_auth.get_azure_maps_auth_headers()
        return first, second

    first, second = asyncio.run(scenario())
    assert first == {"Authorization": "Bearer token-value", "x-ms-client-id": "account-client"}
    assert second == first
    [credential] = FakeCredential.instances
    assert credential.kwargs == {
        "tenant_id": "tenant",
        "client_id": "app-client",
        "client_secret": "secret-value",
    }
    assert credential.scopes == [("https://atlas.microsoft.com/.default",)] * 2

    asyncio.run(azure_maps_auth.close_azure_maps_auth())
    assert credential.closed


def test_token_failure_is_mapped_and_not_logged(maps_env, caplog):
    azure_maps_auth.start_azure_maps_auth()
    FakeCredential.instances[0].fail = True

    with pytest.raises(azure_maps_auth.AzureMapsAuthError):
        asyncio.run(azure_maps_auth.get_azure_maps_auth_headers())
    assert "secret-value" not in caplog.text
    assert "AADSTS" not in caplog.text


def _run_against_fake_maps(monkeypatch, status, body=None):
    """Esegue geocode_address contro un server HTTP locale che imita Azure Maps."""
    received = {}

    async def handler(request):
        received["headers"] = dict(request.headers)
        received["query"] = dict(request.query)
        return web.json_response(body or {}, status=status)

    async def scenario():
        app = web.Application()
        app.router.add_get("/geocode", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        monkeypatch.setattr(maps_service, "AZURE_MAPS_BASE_URL", f"http://127.0.0.1:{port}")
        maps_service.start_maps_session()
        try:
            return await maps_service.geocode_address("Napoli")
        finally:
            await maps_service.close_maps_session()
            await runner.cleanup()

    return received, scenario


def test_rest_call_sends_bearer_and_client_id(maps_env, monkeypatch, caplog):
    caplog.set_level("INFO")
    azure_maps_auth.start_azure_maps_auth()
    received, scenario = _run_against_fake_maps(monkeypatch, 200, {"features": []})

    assert asyncio.run(scenario()) == {"features": []}
    assert received["headers"]["Authorization"] == "Bearer token-value"
    assert received["headers"]["x-ms-client-id"] == "account-client"
    assert "subscription-key" not in received["query"]
    assert received["query"]["api-version"] == maps_service.GEOCODING_API_VERSION
    assert "token-value" not in caplog.text
    app_logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("app."))
    assert "Napoli" not in app_logs  # il server finto registra la query nel suo access log
    assert "[Azure Maps] GET /geocode | stato: 200" in caplog.text


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, azure_maps_auth.AzureMapsAuthError),
        (403, maps_service.AzureMapsAuthorizationError),
        (500, maps_service.AzureMapsRequestError),
    ],
)
def test_rest_errors_are_mapped(maps_env, monkeypatch, status, error):
    azure_maps_auth.start_azure_maps_auth()
    _, scenario = _run_against_fake_maps(monkeypatch, status)

    with pytest.raises(error):
        asyncio.run(scenario())


@pytest.mark.skipif(
    os.getenv("RUN_AZURE_MAPS_INTEGRATION_TESTS") != "1",
    reason="Set RUN_AZURE_MAPS_INTEGRATION_TESTS=1 e le variabili MAPS_* per provare Azure Maps reale.",
)
def test_real_azure_maps_access_with_entra_id():
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    assert azure_maps_auth.start_azure_maps_auth(), "Variabili MAPS_* non impostate"

    async def scenario():
        maps_service.start_maps_session()
        try:
            return await maps_service.geocode_address("Piazza del Plebiscito, Napoli")
        finally:
            await maps_service.close_maps_session()
            await azure_maps_auth.close_azure_maps_auth()

    result = asyncio.run(scenario())
    assert result.get("features"), "Azure Maps non ha restituito risultati"


def _token_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import maps

    maps._requests_by_client.clear()
    app = FastAPI()
    app.include_router(maps.router)
    return TestClient(app)


def test_token_endpoint_returns_token_without_cache(maps_env):
    azure_maps_auth.start_azure_maps_auth()

    response = _token_client().get("/maps/token")

    assert response.status_code == 200
    assert response.json() == {
        "accessToken": "token-value",
        "expiresOn": 9999999999,
        "clientId": "account-client",
    }
    assert response.headers["cache-control"] == "no-store"
    assert "secret-value" not in response.text


def test_token_endpoint_unavailable_when_not_configured(monkeypatch):
    for name in azure_maps_auth.MAPS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    azure_maps_auth.start_azure_maps_auth()

    response = _token_client().get("/maps/token")

    assert response.status_code == 503
    assert "token" not in response.json()


def test_token_endpoint_rate_limited_per_client(maps_env):
    from app.routes import maps

    azure_maps_auth.start_azure_maps_auth()
    client = _token_client()

    for _ in range(maps.TOKEN_RATE_LIMIT):
        assert client.get("/maps/token", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    limited = client.get("/maps/token", headers={"X-Forwarded-For": "1.1.1.1"})
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"
    # Un altro client non è limitato
    assert client.get("/maps/token", headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200


def test_health_maps_reports_token_state(maps_env, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    client = TestClient(main.app)  # senza "with": il lifespan (Cosmos) non parte
    assert client.get("/health/maps").status_code == 503

    azure_maps_auth.start_azure_maps_auth()
    assert client.get("/health/maps").status_code == 200

    FakeCredential.instances[0].fail = True
    assert client.get("/health/maps").status_code == 503
