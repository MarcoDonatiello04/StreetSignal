import logging
import os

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
database = None
container = None


async def connect_to_cosmos():
    """Inizializza il client e verifica la connessione a Cosmos DB."""
    global credential, client, database, container

    # Su Azure usa la Managed Identity indicata da AZURE_CLIENT_ID, in locale "az login"
    credential = DefaultAzureCredential()
    client = CosmosClient(url=COSMOS_ENDPOINT, credential=credential)

    try:
        database = client.get_database_client(COSMOS_DATABASE)
        container = database.get_container_client(COSMOS_CONTAINER)

        # Verifica che database e container siano raggiungibili
        await database.read()
        await container.read()

        logger.info(
            "Connessione a Cosmos DB riuscita (database=%s, container=%s)",
            COSMOS_DATABASE,
            COSMOS_CONTAINER,
        )

    except Exception:
        await client.close()
        await credential.close()
        credential = None
        client = None
        database = None
        container = None
        logger.exception("Errore durante la connessione a Cosmos DB")
        raise


async def close_cosmos():
    """Chiude client e credenziale quando l'applicazione termina."""
    global credential, client, database, container

    if client is not None:
        await client.close()
        await credential.close()
        credential = None
        client = None
        database = None
        container = None

    logger.info("Connessione a Cosmos DB chiusa.")


def get_container(name: str = "reports"):
    """Restituisce il container indicato dal nome logico (default: reports)."""
    if container is None or database is None:
        raise RuntimeError("Cosmos DB non è stato inizializzato.")

    if name == "reports":
        return container
    # Nessuna chiamata di rete: un container mancante emerge alla prima operazione
    return client.get_database_client(COSMOS_EVENTS_DATABASE).get_container_client(
        CONTAINER_NAMES[name]
    )
