import logging
import os

from azure.core.exceptions import AzureError
from azure.cosmos.aio import CosmosClient
from azure.identity.aio import DefaultAzureCredential

import app.core.config  # noqa: F401  carica il file .env

logger = logging.getLogger(__name__)

# Configurazione letta dalle variabili d'ambiente
COSMOS_ENDPOINT = os.environ["COSMOS_ENDPOINT"]
COSMOS_DATABASE = os.environ["COSMOS_DATABASE"]
COSMOS_CONTAINER = os.environ["COSMOS_CONTAINER"]
COSMOS_EVENTS_CONTAINER = os.getenv("COSMOS_EVENTS_CONTAINER", "Events")
COSMOS_PARTICIPANTS_CONTAINER = os.getenv("COSMOS_PARTICIPANTS_CONTAINER", "EventParticipants")
# Database di Events ed EventParticipants: per default lo stesso dei Report. Può essere
# separato (es. throughput condiviso) quando il limite RU/s dell'account non basta per
# un throughput dedicato a ogni container.
COSMOS_EVENTS_DATABASE = os.getenv("COSMOS_EVENTS_DATABASE", COSMOS_DATABASE)

# Un valore vuoto deve bloccare l'avvio come uno mancante: Cosmos non viene contattato qui
if not (COSMOS_ENDPOINT and COSMOS_DATABASE and COSMOS_CONTAINER):
    raise ValueError("COSMOS_ENDPOINT, COSMOS_DATABASE e COSMOS_CONTAINER non possono essere vuote")

# Nome logico usato dal codice -> nome reale del container su Cosmos DB
CONTAINER_NAMES = {
    "reports": COSMOS_CONTAINER,
    "events": COSMOS_EVENTS_CONTAINER,
    "participants": COSMOS_PARTICIPANTS_CONTAINER,
}


def _env_flag(name: str, default: bool) -> bool:
    """Legge un flag booleano dalle variabili d'ambiente."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Flag configurabili per il monitoraggio query/index metrics
POPULATE_QUERY_METRICS = _env_flag("COSMOS_POPULATE_QUERY_METRICS", True)
POPULATE_INDEX_METRICS = _env_flag("COSMOS_POPULATE_INDEX_METRICS", False)

# Riferimenti condivisi all'interno dell'applicazione
credential: DefaultAzureCredential | None = None
client: CosmosClient | None = None


def start_cosmos() -> None:
    """Crea l'unico client dell'app, senza chiamate di rete: si collega alla prima operazione.

    Così l'app parte anche se Cosmos è irraggiungibile e si ricollega da sola quando torna.
    """
    global credential, client
    # Su Azure usa la Managed Identity indicata da AZURE_CLIENT_ID, in locale "az login"
    credential = DefaultAzureCredential()
    client = CosmosClient(url=COSMOS_ENDPOINT, credential=credential)


async def check_cosmos() -> bool:
    """Verifica che i container usati dall'app siano leggibili; la causa di un errore va nei log."""
    try:
        for name in CONTAINER_NAMES:
            await get_container(name).read()
    except Exception:
        logger.exception("Cosmos DB non disponibile")
        return False
    logger.info("Connessione a Cosmos DB riuscita")
    return True


async def close_cosmos():
    """Chiude client e credenziale quando l'applicazione termina."""
    global credential, client

    if client is not None:
        await client.close()
        await credential.close()
        credential = None
        client = None

    logger.info("Connessione a Cosmos DB chiusa.")


def get_container(name: str = "reports"):
    """Restituisce il container indicato dal nome logico (default: reports)."""
    if client is None:
        raise RuntimeError("Cosmos DB non è stato inizializzato.")

    # Nessuna chiamata di rete: un container mancante emerge alla prima operazione
    database = COSMOS_DATABASE if name == "reports" else COSMOS_EVENTS_DATABASE
    return client.get_database_client(database).get_container_client(CONTAINER_NAMES[name])


def is_cosmos_unavailable(error: Exception) -> bool:
    """True se Cosmos non può servire la richiesta (rete, identità, ruolo, RU esaurite, guasto).

    Restano fuori gli errori della richiesta stessa (400, 404, 409, 412): riprovare non li risolve.
    """
    if not isinstance(error, AzureError):
        return False
    code = getattr(error, "status_code", None)
    return code is None or code in {401, 403, 408, 410, 429, 449} or code >= 500
