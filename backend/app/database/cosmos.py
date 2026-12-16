import logging
import os
from pathlib import Path

from azure.cosmos.aio import CosmosClient
from dotenv import load_dotenv

load_dotenv()
load_dotenv(Path(__file__).resolve().parents[3] / ".env")

logger = logging.getLogger(__name__)

# Configurazione letta dalle variabili d'ambiente
COSMOS_ENDPOINT = os.environ["COSMOS_ENDPOINT"]
COSMOS_KEY = os.environ["COSMOS_KEY"]
COSMOS_DATABASE = os.environ["COSMOS_DATABASE"]
COSMOS_CONTAINER = os.environ["COSMOS_CONTAINER"]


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
client: CosmosClient | None = None
container = None


async def connect_to_cosmos():
    """Inizializza il client e verifica la connessione a Cosmos DB."""
    global client, container

    client = CosmosClient(
        url=COSMOS_ENDPOINT,
        credential=COSMOS_KEY,
    )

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
        client = None
        container = None
        logger.exception("Errore durante la connessione a Cosmos DB")
        raise


async def close_cosmos():
    """Chiude il client quando l'applicazione termina."""
    global client, container

    if client is not None:
        await client.close()
        client = None
        container = None

    logger.info("Connessione a Cosmos DB chiusa.")


def get_container():
    """Restituisce il container da utilizzare negli endpoint."""
    if container is None:
        raise RuntimeError("Cosmos DB non è stato inizializzato.")

    return container
