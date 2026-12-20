"""Autenticazione verso Azure Maps con Microsoft Entra ID (OAuth 2.0 Client Credentials).

Il backend ottiene un access token per lo scope di Azure Maps con l'App Registration del
tenant in cui risiede l'account Maps. Una sola istanza di ClientSecretCredential vive per
tutta la durata dell'applicazione (aperta e chiusa nel lifespan di FastAPI), così l'SDK
riutilizza e rinnova i token dalla propria cache.

Token e Client Secret non vengono mai registrati nei log. Il Client Secret non esce mai
dal backend; il token (solo ruolo Azure Maps Data Reader) è consegnato al browser da GET /maps/token.
"""
import logging
import os

from azure.core.credentials import AccessToken
from azure.core.exceptions import ClientAuthenticationError
from azure.identity.aio import ClientSecretCredential

logger = logging.getLogger(__name__)

AZURE_MAPS_SCOPE = "https://atlas.microsoft.com/.default"
MAPS_ENV_VARS = (
    "MAPS_TENANT_ID",
    "MAPS_APP_CLIENT_ID",
    "MAPS_APP_CLIENT_SECRET",
    "MAPS_ACCOUNT_CLIENT_ID",
)

_credential: ClientSecretCredential | None = None
_account_client_id: str | None = None


class AzureMapsAuthError(Exception):
    """Errore di autenticazione o configurazione verso Azure Maps."""


class AzureMapsNotConfiguredError(AzureMapsAuthError):
    """Le variabili d'ambiente MAPS_* non sono impostate."""


def start_azure_maps_auth() -> bool:
    """Crea la credenziale condivisa. Restituisce False se Azure Maps non è configurato."""
    global _credential, _account_client_id

    values = {name: (os.getenv(name) or "").strip() for name in MAPS_ENV_VARS}
    missing = [name for name, value in values.items() if not value]
    if len(missing) == len(MAPS_ENV_VARS):
        # Ambiente locale senza Azure Maps: il backend parte, le chiamate Maps falliscono.
        logger.warning("Autenticazione Azure Maps non configurata (variabili MAPS_* assenti).")
        return False
    if missing:
        raise AzureMapsNotConfiguredError(
            f"Configurazione Azure Maps incompleta, mancano: {', '.join(missing)}"
        )

    _credential = ClientSecretCredential(
        tenant_id=values["MAPS_TENANT_ID"],
        client_id=values["MAPS_APP_CLIENT_ID"],
        client_secret=values["MAPS_APP_CLIENT_SECRET"],
    )
    _account_client_id = values["MAPS_ACCOUNT_CLIENT_ID"]
    logger.info("Autenticazione Azure Maps tramite Entra ID inizializzata.")
    return True


async def close_azure_maps_auth() -> None:
    """Chiude la credenziale (e il suo trasporto HTTP) alla chiusura dell'applicazione."""
    global _credential, _account_client_id

    if _credential is not None:
        await _credential.close()
    _credential = None
    _account_client_id = None


async def get_azure_maps_token() -> tuple[AccessToken, str]:
    """Access token Entra ID per Azure Maps (dalla cache dell'SDK) e client ID dell'account."""
    if _credential is None or _account_client_id is None:
        raise AzureMapsNotConfiguredError("Autenticazione Azure Maps non inizializzata.")

    try:
        access_token = await _credential.get_token(AZURE_MAPS_SCOPE)
    except ClientAuthenticationError as exc:
        # Il messaggio di Entra ID (codice AADSTS) non contiene segreti ma può essere lungo:
        # basta il tipo per la diagnosi, il dettaglio resta nell'eccezione concatenata.
        logger.error("Richiesta del token Entra ID per Azure Maps fallita (%s).", type(exc).__name__)
        raise AzureMapsAuthError("Impossibile ottenere il token Entra ID per Azure Maps.") from exc

    return access_token, _account_client_id


async def get_azure_maps_auth_headers() -> dict[str, str]:
    """Header da aggiungere a ogni chiamata REST del backend verso Azure Maps."""
    access_token, account_client_id = await get_azure_maps_token()
    return {
        "Authorization": f"Bearer {access_token.token}",
        "x-ms-client-id": account_client_id,
    }
