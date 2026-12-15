from app.database.cosmos import get_container



async def create_item(item: dict):
    """Inserisce un nuovo documento nel container Cosmos DB."""
    container = get_container()

    try:
        return await container.create_item(
            body=item
        )
    except Exception as e:
        print(f"Errore durante la creazione dell'item: {e}")
        raise


async def get_item(item_id: str, partition_key: str):
    """Recupera un documento tramite ID e partition key."""
    container = get_container()

    try:
        return await container.read_item(
            item=item_id,
            partition_key=partition_key
        )
    except Exception as e:
        print(f"Errore durante il recupero dell'item: {e}")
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
    except Exception as e:
        print(f"Errore durante l'esecuzione della query: {e}")
        raise

    return items


async def get_items_by_geocells(geocells: list[str]):
    """Recupera i documenti appartenenti a una lista di geoCell."""
    if not geocells:
        return []

    return await query_items(
        query="SELECT * FROM c WHERE ARRAY_CONTAINS(@geocells, c.geoCell)",
        parameters=[{"name": "@geocells", "value": list(dict.fromkeys(geocells))}],
    )


async def delete_item(item_id: str, partition_key: str):
    """Elimina un documento tramite ID e partition key."""
    container = get_container()

    try:
        await container.delete_item(
            item=item_id,
            partition_key=partition_key
        )
    except Exception as e:
        print(f"Errore durante l'eliminazione dell'item: {e}")
        raise
