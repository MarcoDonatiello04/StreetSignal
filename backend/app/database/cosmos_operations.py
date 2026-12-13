import logging

from azure.cosmos.exceptions import CosmosHttpResponseError

from app.database.cosmos import get_container

logger = logging.getLogger("uvicorn.error")


def _log_cosmos_error(operation: str, exc: Exception) -> None:
    """Registra l'errore Cosmos DB senza esporre payload o dati personali."""
    if isinstance(exc, CosmosHttpResponseError):
        logger.error(
            "Errore Cosmos DB (%s): error_type=%s status_code=%s",
            operation,
            type(exc).__name__,
            exc.status_code,
        )
        return

    logger.error(
        "Errore Cosmos DB (%s): error_type=%s",
        operation,
        type(exc).__name__,
    )


async def create_item(item: dict):
    """Inserisce un nuovo documento nel container Cosmos DB."""
    container = get_container()

    try:
        return await container.create_item(
            body=item
        )
    except Exception as exc:
        _log_cosmos_error("create_item", exc)
        raise


async def get_item(item_id: str, partition_key: str):
    """Recupera un documento tramite ID e partition key."""
    container = get_container()

    try:
        return await container.read_item(
            item=item_id,
            partition_key=partition_key
        )
    except Exception as exc:
        _log_cosmos_error("get_item", exc)
        raise


async def query_items(
    query: str,
    parameters: list[dict] | None = None
):
    """Esegue una query SQL e restituisce i documenti trovati."""
    container = get_container()

    items = []

    try:
        async for item in container.query_items(
            query=query,
            parameters=parameters or []
        ):
            items.append(item)
    except Exception as exc:
        _log_cosmos_error("query_items", exc)
        raise

    return items


async def delete_item(item_id: str, partition_key: str):
    """Elimina un documento tramite ID e partition key."""
    container = get_container()

    try:
        await container.delete_item(
            item=item_id,
            partition_key=partition_key
        )
    except Exception as exc:
        _log_cosmos_error("delete_item", exc)
        raise
