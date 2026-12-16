
from app.database.cosmos import get_container


def log_request_charge(operation: str):
    """Crea una callback per registrare le RU consumate da Cosmos DB."""

    def response_hook(headers, *args):
        charge = headers.get("x-ms-request-charge")

        if charge is not None:
            print(
                f"[Cosmos DB] {operation} "
                f"| RU consumate: {float(charge):.2f}"
            )

    return response_hook


async def create_item(item: dict):
    """Inserisce un documento e registra le RU consumate."""
    container = get_container()

    try:
        return await container.create_item(
            body=item,
            response_hook=log_request_charge("CREATE")
        )
    except Exception as e:
        print(f"Errore durante la creazione dell'item: {e}")
        raise


async def get_item(item_id: str, partition_key: str):
    """Recupera un documento e registra le RU consumate."""
    container = get_container()

    try:
        return await container.read_item(
            item=item_id,
            partition_key=partition_key,
            response_hook=log_request_charge("READ")
        )
    except Exception as e:
        print(f"Errore durante il recupero dell'item: {e}")
        raise


async def query_items(
    query: str,
    parameters: list[dict] | None = None,
    partition_key: str | None = None,
    include_request_charge: bool = False
):
    """
    Esegue una query e registra le RU consumate.

    Se include_request_charge=True, restituisce:
        (documenti, RU_totali)
    Altrimenti restituisce soltanto:
        documenti
    """
    container = get_container()

    items = []
    request_charges = []

    def capture_response_headers(headers, *args):
        charge = headers.get("x-ms-request-charge")

        if charge is not None:
            request_charges.append(float(charge))

    try:
        results = container.query_items(
            query=query,
            parameters=parameters or [],
            partition_key=partition_key,
            response_hook=capture_response_headers
        )

        async for item in results:
            items.append(item)

        total_ru = sum(request_charges)

        print(
            f"[Cosmos DB] QUERY "
            f"| RU consumate: {total_ru:.2f} "
            f"| Pagine: {len(request_charges)} "
            f"| Documenti: {len(items)}"
        )

        if include_request_charge:
            return items, total_ru

        return items

    except Exception as e:
        print(f"Errore durante l'esecuzione della query: {e}")
        raise


async def get_items_by_geocells(geocells: list[str]):
    """
    Recupera i documenti da più geoCell e registra
    il consumo RU complessivo dell'operazione.
    """
    if not geocells:
        return []

    unique_geocells = list(dict.fromkeys(geocells))

    items = []
    total_ru = 0.0

    try:
        for geo_cell in unique_geocells:
            results, request_charge = await query_items(
                query="SELECT * FROM c WHERE c.geoCell = @geoCell",
                parameters=[
                    {"name": "@geoCell", "value": geo_cell}
                ],
                partition_key=geo_cell,
                include_request_charge=True
            )

            items.extend(results)
            total_ru += request_charge

        print(
            f"[Cosmos DB] GET_ITEMS_BY_GEOCELLS "
            f"| GeoCell interrogate: {len(unique_geocells)} "
            f"| RU totali: {total_ru:.2f} "
            f"| Documenti restituiti: {len(items)}"
        )

        return items

    except Exception as e:
        print(
            f"Errore durante il recupero dei documenti "
            f"per geoCell: {e}"
        )
        raise


async def delete_item(item_id: str, partition_key: str):
    """Elimina un documento e registra le RU consumate."""
    container = get_container()

    try:
        await container.delete_item(
            item=item_id,
            partition_key=partition_key,
            response_hook=log_request_charge("DELETE")
        )
    except Exception as e:
        print(f"Errore durante l'eliminazione dell'item: {e}")
        raise
