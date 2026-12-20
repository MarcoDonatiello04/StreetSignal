import logging

from azure.core import MatchConditions
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosHttpResponseError,
    CosmosResourceExistsError,
)

from app.database.cosmos import (
    POPULATE_INDEX_METRICS,
    POPULATE_QUERY_METRICS,
    get_container,
)
from app.database.cosmos_metrics import (
    CosmosMetricsHook,
    log_crud_metrics,
    log_query_metrics,
)

logger = logging.getLogger(__name__)


async def create_item(
    item: dict,
    container_name: str = "reports",
    partition_key_field: str = "geoCell",
):
    """Inserisce un nuovo documento nel container Cosmos DB e registra le RU consumate.

    Un documento già esistente solleva CosmosResourceExistsError (409) senza log di errore:
    per alcuni container (EventParticipants) è un esito atteso.
    """
    container = get_container(container_name)
    hook = CosmosMetricsHook("CREATE")

    try:
        result = await container.create_item(
            body=item,
            response_hook=hook,
        )
        log_crud_metrics("CREATE", hook, partition_key=item.get(partition_key_field))
        return result
    except CosmosResourceExistsError:
        raise
    except Exception:
        logger.exception("Errore durante la creazione dell'item su Cosmos DB")
        raise


async def get_item(item_id: str, partition_key: str, container_name: str = "reports"):
    """Recupera un documento tramite ID e partition key e registra le RU consumate."""
    container = get_container(container_name)
    hook = CosmosMetricsHook("READ")

    try:
        result = await container.read_item(
            item=item_id,
            partition_key=partition_key,
            response_hook=hook,
        )
        log_crud_metrics("READ", hook, partition_key=partition_key)
        return result
    except Exception:
        logger.exception("Errore durante il recupero dell'item su Cosmos DB")
        raise


async def query_items(
    query: str,
    parameters: list[dict] | None = None,
    partition_key: str | None = None,
    *,
    populate_query_metrics: bool | None = None,
    populate_index_metrics: bool | None = None,
    _metrics_collector: list[CosmosMetricsHook] | None = None,
    _geo_cell: str | None = None,
    container_name: str = "reports",
):
    """
    Esegue una query SQL, eventualmente limitandola a una partizione,
    e registra RU, Query Metrics e Index Metrics (se abilitate).
    """
    container = get_container(container_name)
    hook = CosmosMetricsHook("QUERY")

    use_query_metrics = (
        POPULATE_QUERY_METRICS
        if populate_query_metrics is None
        else populate_query_metrics
    )
    use_index_metrics = (
        POPULATE_INDEX_METRICS
        if populate_index_metrics is None
        else populate_index_metrics
    )

    items = []
    try:
        query_kwargs: dict = {
            "query": query,
            "parameters": parameters or [],
            "populate_query_metrics": use_query_metrics,
            "populate_index_metrics": use_index_metrics,
            "response_hook": hook,
        }
        if partition_key is not None:
            query_kwargs["partition_key"] = partition_key

        async for item in container.query_items(**query_kwargs):
            items.append(item)

        log_query_metrics(
            hook,
            documents_count=len(items),
            partition_key=partition_key,
            geo_cell=_geo_cell,
        )
        if _metrics_collector is not None:
            _metrics_collector.append(hook)

        return items
    except Exception:
        logger.exception("Errore durante l'esecuzione della query su Cosmos DB")
        raise


class InvalidContinuationTokenError(ValueError):
    """Il continuation token ricevuto dal client non è valido per questa query."""


async def query_page(
    query: str,
    parameters: list[dict] | None = None,
    *,
    container_name: str = "reports",
    max_item_count: int,
    continuation_token: str | None = None,
) -> tuple[list[dict], str | None]:
    """Esegue una pagina di query e restituisce (documenti, continuation token).

    Cosmos legge al più `max_item_count` documenti e restituisce un token opaco che dice
    da dove riprendere. Il token va ripassato identico, con la stessa query e gli stessi
    parametri, per ottenere la pagina successiva; None significa che non ci sono altre pagine.
    """
    container = get_container(container_name)
    hook = CosmosMetricsHook("QUERY")
    try:
        pager = container.query_items(
            query=query,
            parameters=parameters or [],
            max_item_count=max_item_count,
            populate_query_metrics=POPULATE_QUERY_METRICS,
            populate_index_metrics=POPULATE_INDEX_METRICS,
            response_hook=hook,
        ).by_page(continuation_token)
        items = []
        async for page in pager:
            items = [item async for item in page]
            break  # solo la prima pagina a partire dal token
        log_query_metrics(hook, documents_count=len(items))
        return items, pager.continuation_token
    except CosmosHttpResponseError as exc:
        # Cosmos risponde 400 a un token malformato o di un'altra query
        if continuation_token is not None and exc.status_code == 400:
            raise InvalidContinuationTokenError() from exc
        logger.exception("Errore durante l'esecuzione della query paginata su Cosmos DB")
        raise
    except Exception:
        logger.exception("Errore durante l'esecuzione della query paginata su Cosmos DB")
        raise


async def get_items_by_geocells(
    geocells: list[str],
    *,
    query: str = "SELECT * FROM c",
    parameters: list[dict] | None = None,
    container_name: str = "reports",
    populate_query_metrics: bool | None = None,
    populate_index_metrics: bool | None = None,
):
    """
    Recupera i documenti interrogando separatamente ogni geoCell (single-partition)
    e registra le RU per singola geoCell, il numero di query e il totale complessivo.
    """
    if not geocells:
        return []

    unique_geocells = list(dict.fromkeys(geocells))
    items = []
    per_geocell_hooks: list[tuple[str, CosmosMetricsHook]] = []

    for geo_cell in unique_geocells:
        collector: list[CosmosMetricsHook] = []
        results = await query_items(
            query=query,
            parameters=parameters,
            partition_key=geo_cell,
            populate_query_metrics=populate_query_metrics,
            populate_index_metrics=populate_index_metrics,
            _metrics_collector=collector,
            _geo_cell=geo_cell,
            container_name=container_name,
        )
        items.extend(results)
        if collector:
            per_geocell_hooks.append((geo_cell, collector[0]))

    # Somma le RU già raccolte per singola geoCell senza effettuare un secondo conteggio
    total_ru = sum(hook.total_ru for _, hook in per_geocell_hooks)
    ru_by_geocell = {
        geo_cell: round(hook.total_ru, 4) for geo_cell, hook in per_geocell_hooks
    }

    logger.info(
        "[Cosmos DB] GET_ITEMS_BY_GEOCELLS | Query eseguite: %d | Documenti totali: %d "
        "| RU totali: %.2f | RU per geoCell: %s",
        len(unique_geocells),
        len(items),
        total_ru,
        ru_by_geocell,
    )

    return items


async def replace_item(
    item: dict,
    etag: str,
    container_name: str = "reports",
    partition_key_field: str = "geoCell",
):
    """Sostituisce un documento solo se il suo ETag non è cambiato (concorrenza ottimistica).

    Se un'altra richiesta lo ha modificato nel frattempo solleva
    CosmosAccessConditionFailedError (412), che il chiamante gestisce rileggendo e riprovando.
    """
    container = get_container(container_name)
    hook = CosmosMetricsHook("REPLACE")

    try:
        result = await container.replace_item(
            item=item["id"],
            body=item,
            etag=etag,
            match_condition=MatchConditions.IfNotModified,
            response_hook=hook,
        )
        log_crud_metrics("REPLACE", hook, partition_key=item.get(partition_key_field))
        return result
    except CosmosAccessConditionFailedError:
        raise
    except Exception:
        logger.exception("Errore durante la sostituzione dell'item su Cosmos DB")
        raise


async def patch_item(
    item_id: str,
    partition_key: str,
    operations: list[dict],
    container_name: str = "reports",
):
    """Applica operazioni di patch atomiche (set, incr, ...) e restituisce il documento aggiornato."""
    container = get_container(container_name)
    hook = CosmosMetricsHook("PATCH")

    try:
        result = await container.patch_item(
            item=item_id,
            partition_key=partition_key,
            patch_operations=operations,
            response_hook=hook,
        )
        log_crud_metrics("PATCH", hook, partition_key=partition_key)
        return result
    except Exception:
        logger.exception("Errore durante la patch dell'item su Cosmos DB")
        raise


async def delete_item(
    item_id: str,
    partition_key: str,
    container_name: str = "reports",
    etag: str | None = None,
):
    """Elimina un documento tramite ID e partition key e registra le RU consumate.

    Con `etag` elimina solo se il documento non è cambiato, altrimenti solleva 412.
    """
    container = get_container(container_name)
    hook = CosmosMetricsHook("DELETE")
    conditional = (
        {"etag": etag, "match_condition": MatchConditions.IfNotModified} if etag else {}
    )

    try:
        await container.delete_item(
            item=item_id,
            partition_key=partition_key,
            response_hook=hook,
            **conditional,
        )
        log_crud_metrics("DELETE", hook, partition_key=partition_key)
    except CosmosAccessConditionFailedError:
        raise
    except Exception:
        logger.exception("Errore durante l'eliminazione dell'item su Cosmos DB")
        raise
