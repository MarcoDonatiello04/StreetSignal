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
    parameters: list[dict] | None = None,
    partition_key: str | None = None
):
    """Esegue una query SQL, eventualmente limitandola a una partizione."""
    container = get_container()

    items = []

    try:
        async for item in container.query_items(
            query=query,
            parameters=parameters or [],
            partition_key=partition_key
        ):
            items.append(item)

    except Exception as e:
        print(f"Errore durante l'esecuzione della query: {e}")
        raise

    return items


async def get_items_by_geocells(geocells: list[str]):
    """Recupera i documenti interrogando separatamente ogni geoCell."""
    if not geocells:
        return []

    unique_geocells = list(dict.fromkeys(geocells))
    items = []

    for geo_cell in unique_geocells:
        results = await query_items(
            query="SELECT * FROM c WHERE c.geoCell = @geoCell",
            parameters=[
                {"name": "@geoCell", "value": geo_cell}
            ],
            partition_key=geo_cell
        )

        items.extend(results)

    return items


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
