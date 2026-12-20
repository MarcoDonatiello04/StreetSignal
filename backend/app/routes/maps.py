import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.core.azure_maps_auth import AzureMapsAuthError, get_azure_maps_token

router = APIRouter(
    prefix="/maps",
    tags=["Maps"]
)

# Richieste di token consentite per client in una finestra di 60 secondi. Il frontend ne
# chiede uno all'avvio e poi solo al rinnovo (circa ogni ora), quindi il limite è largo.
TOKEN_RATE_LIMIT = 20
TOKEN_RATE_WINDOW_S = 60.0
_requests_by_client: dict[str, deque[float]] = defaultdict(deque)


def _client_key(request: Request) -> str:
    # shortcut: X-Forwarded-For è impostabile dal client e il conteggio vive in memoria per replica; usare il rate limiting dell'ingress/API Management se serve un limite rigoroso
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(client: str) -> None:
    now = time.monotonic()
    if len(_requests_by_client) > 10_000:
        # Evita che client sempre diversi facciano crescere la memoria senza limite
        _requests_by_client.clear()
    timestamps = _requests_by_client[client]
    while timestamps and now - timestamps[0] > TOKEN_RATE_WINDOW_S:
        timestamps.popleft()
    if len(timestamps) >= TOKEN_RATE_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Troppe richieste di token Azure Maps, riprova tra poco.",
            headers={"Retry-After": str(int(TOKEN_RATE_WINDOW_S))},
        )
    timestamps.append(now)


@router.get("/token")
async def get_maps_token(request: Request, response: Response):
    """Token Entra ID per l'SDK Azure Maps del browser (solo ruolo Azure Maps Data Reader)."""
    _check_rate_limit(_client_key(request))
    try:
        access_token, client_id = await get_azure_maps_token()
    except AzureMapsAuthError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autenticazione Azure Maps non disponibile.",
        )

    response.headers["Cache-Control"] = "no-store"
    return {
        "accessToken": access_token.token,
        "expiresOn": access_token.expires_on,
        "clientId": client_id,
    }
