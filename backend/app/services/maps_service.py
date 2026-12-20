"""Chiamate REST del backend verso Azure Maps, autenticate con Microsoft Entra ID.

Nessun fallback alla Shared Key: se il token non è disponibile la chiamata fallisce.
"""
import logging
import time
from typing import Any

import aiohttp

from app.core.azure_maps_auth import AzureMapsAuthError, get_azure_maps_auth_headers

logger = logging.getLogger(__name__)

AZURE_MAPS_BASE_URL = "https://atlas.microsoft.com"
GEOCODING_API_VERSION = "2026-01-01"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)

# Sessione HTTP unica per tutta l'applicazione (come il client Cosmos e la credenziale):
# riusa connessioni e DNS invece di aprirne di nuove a ogni chiamata.
_session: aiohttp.ClientSession | None = None


def start_maps_session() -> None:
    global _session
    _session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)


async def close_maps_session() -> None:
    global _session
    if _session is not None:
        await _session.close()
    _session = None


class AzureMapsAuthorizationError(AzureMapsAuthError):
    """Token valido ma senza permessi sulla risorsa (ruolo o x-ms-client-id errati)."""


class AzureMapsRequestError(Exception):
    """Errore di rete o risposta non riuscita di Azure Maps."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


async def azure_maps_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET autenticato verso Azure Maps; restituisce il JSON della risposta."""
    if _session is None:
        raise AzureMapsRequestError("Sessione HTTP Azure Maps non inizializzata.")
    headers = await get_azure_maps_auth_headers()
    url = f"{AZURE_MAPS_BASE_URL}{path}"
    started = time.perf_counter()

    try:
        async with _session.get(url, params=params, headers=headers) as response:
            # Metrica per chiamata, come le RU di Cosmos: percorso, stato e latenza (mai token o query)
            logger.info(
                "[Azure Maps] GET %s | stato: %d | durata: %.0f ms",
                path, response.status, (time.perf_counter() - started) * 1000,
            )
            if response.status == 401:
                logger.error("Azure Maps ha rifiutato il token (401) su %s.", path)
                raise AzureMapsAuthError("Token Entra ID rifiutato da Azure Maps.")
            if response.status == 403:
                logger.error("Azure Maps ha negato l'accesso (403) su %s.", path)
                raise AzureMapsAuthorizationError(
                    "Accesso negato da Azure Maps: controllare il ruolo Azure Maps Data Reader "
                    "e MAPS_ACCOUNT_CLIENT_ID."
                )
            if response.status >= 400:
                logger.error("Azure Maps ha risposto %s su %s.", response.status, path)
                raise AzureMapsRequestError(
                    f"Azure Maps ha risposto con stato {response.status}.", response.status
                )
            return await response.json()
    except (aiohttp.ClientError, TimeoutError) as exc:
        logger.error("Chiamata ad Azure Maps fallita su %s (%s).", path, type(exc).__name__)
        raise AzureMapsRequestError("Azure Maps non raggiungibile.") from exc


async def geocode_address(query: str) -> dict[str, Any]:
    """Geocoding di un indirizzo (Azure Maps Search, Get Geocoding)."""
    return await azure_maps_get(
        "/geocode",
        {"api-version": GEOCODING_API_VERSION, "query": query, "top": 1},
    )
