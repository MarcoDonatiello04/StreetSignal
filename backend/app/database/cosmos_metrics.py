import base64
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Mapping

logger = logging.getLogger("app.database.cosmos.metrics")

REQUEST_CHARGE_HEADER = "x-ms-request-charge"
QUERY_METRICS_HEADER = "x-ms-documentdb-query-metrics"
INDEX_METRICS_HEADER = "x-ms-cosmos-index-utilization"


def _get_header_case_insensitive(
    headers: Mapping[str, Any] | None,
    name: str,
) -> Any:
    """Recupera un header in modo case-insensitive da dict o CIMultiDictProxy."""
    if not headers:
        return None
    if name in headers:
        return headers[name]
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return value
    return None


def parse_request_charge(headers: Mapping[str, Any] | None) -> float | None:
    """Estrae il valore float di x-ms-request-charge dagli header HTTP."""
    raw = _get_header_case_insensitive(headers, REQUEST_CHARGE_HEADER)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning("Header %s non valido: %r", REQUEST_CHARGE_HEADER, raw)
        return None


def parse_query_metrics(raw_header: Any) -> dict[str, int | float | str]:
    """
    Analizza l'header x-ms-documentdb-query-metrics (coppie chiave=valore separate da ';').
    Preserva tutti i campi restituiti da Cosmos DB convertendo i valori numerici.
    """
    if not raw_header or not isinstance(raw_header, str):
        return {}

    parsed: dict[str, int | float | str] = {}
    for segment in raw_header.split(";"):
        part = segment.strip()
        if not part or "=" not in part:
            continue
        key, raw_val = part.split("=", 1)
        key = key.strip()
        raw_val = raw_val.strip()
        if not key:
            continue
        try:
            if "." in raw_val or "e" in raw_val.lower():
                parsed[key] = float(raw_val)
            else:
                parsed[key] = int(raw_val)
        except ValueError:
            parsed[key] = raw_val
    return parsed


def parse_index_metrics(raw_header: Any) -> dict[str, Any]:
    """
    Analizza l'header x-ms-cosmos-index-utilization.

    In azure-cosmos 4.17.1:
    - Nel percorso standard l'SDK decodifica già l'header in dict prima del response_hook.
    - Nel percorso paginato/feed-range può passare la stringa base64 JSON grezza.
    """
    if raw_header is None:
        return {}
    if isinstance(raw_header, dict):
        return raw_header
    if not isinstance(raw_header, str):
        return {}

    try:
        decoded = base64.b64decode(raw_header).decode("utf-8")
        data = json.loads(decoded)
        return data if isinstance(data, dict) else {}
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("Impossibile decodificare %s", INDEX_METRICS_HEADER)
        return {}


def detect_suboptimal_index_usage(index_metrics: dict[str, Any]) -> list[str]:
    """
    Individua indicazioni di utilizzo non ottimale degli indici
    dalle metriche restituite da Cosmos DB.
    """
    if not index_metrics:
        return []

    findings: list[str] = []
    potential_single = index_metrics.get("PotentialSingleIndexes") or []
    potential_composite = index_metrics.get("PotentialCompositeIndexes") or []
    potential_generic = index_metrics.get("PotentialIndexes") or []

    for idx in potential_single:
        findings.append(f"Indice singolo potenziale suggerito: {idx}")
    for idx in potential_composite:
        findings.append(f"Indice composito potenziale suggerito: {idx}")
    for idx in potential_generic:
        findings.append(f"Indice potenziale suggerito: {idx}")

    utilized_single = index_metrics.get("UtilizedSingleIndexes") or []
    utilized_composite = index_metrics.get("UtilizedCompositeIndexes") or []
    utilized_generic = index_metrics.get("UtilizedIndexes") or []

    if not (utilized_single or utilized_composite or utilized_generic) and findings:
        findings.append("Nessun indice utilizzato per i filtri della query.")

    return findings


@dataclass
class HttpResponseMetrics:
    """Metriche raccolte da una singola risposta HTTP di Cosmos DB."""

    request_index: int
    request_charge: float | None = None
    query_metrics: dict[str, int | float | str] = field(default_factory=dict)
    index_metrics: dict[str, Any] = field(default_factory=dict)


class CosmosMetricsHook:
    """
    Callback stateful per response_hook di azure-cosmos (per singola operazione).

    Implementa clear() perché ContainerProxy.query_items() lo invoca all'avvio
    dell'iterazione; ogni invocazione HTTP durante la query accoda una voce separata
    evitando doppi conteggi o aggregazioni improprie di query/index metrics.
    """

    def __init__(self, operation: str) -> None:
        self.operation = operation
        self.responses: list[HttpResponseMetrics] = []

    def clear(self) -> None:
        self.responses.clear()

    def __call__(self, headers: Mapping[str, Any], _result: Any = None) -> None:
        charge = parse_request_charge(headers)
        raw_query_metrics = _get_header_case_insensitive(headers, QUERY_METRICS_HEADER)
        raw_index_metrics = _get_header_case_insensitive(headers, INDEX_METRICS_HEADER)

        entry = HttpResponseMetrics(
            request_index=len(self.responses) + 1,
            request_charge=charge,
            query_metrics=parse_query_metrics(raw_query_metrics),
            index_metrics=parse_index_metrics(raw_index_metrics),
        )
        self.responses.append(entry)

    @property
    def total_ru(self) -> float:
        return sum(r.request_charge for r in self.responses if r.request_charge is not None)

    @property
    def http_requests_count(self) -> int:
        return len(self.responses)


def log_crud_metrics(
    operation: str,
    hook: CosmosMetricsHook,
    *,
    partition_key: str | None = None,
) -> None:
    """Registra il consumo RU di un'operazione CRUD puntuale (CREATE, READ, DELETE)."""
    pk_info = f" | partition_key={partition_key}" if partition_key is not None else ""
    if hook.http_requests_count == 0:
        logger.info(
            "[Cosmos DB] %s%s | RU: n/d (nessun header ricevuto)",
            operation,
            pk_info,
        )
        return

    logger.info(
        "[Cosmos DB] %s%s | RU consumate: %.2f | Richieste HTTP: %d",
        operation,
        pk_info,
        hook.total_ru,
        hook.http_requests_count,
    )


def log_query_metrics(
    hook: CosmosMetricsHook,
    *,
    documents_count: int,
    partition_key: str | None = None,
    geo_cell: str | None = None,
) -> None:
    """
    Registra il consumo RU totale della query e, per ogni singola risposta HTTP,
    le Query Metrics e le eventuali Index Metrics senza aggregazioni improprie.
    """
    scope = (
        f"geoCell={geo_cell}"
        if geo_cell is not None
        else (f"partition_key={partition_key}" if partition_key is not None else "cross-partition")
    )

    logger.info(
        "[Cosmos DB] QUERY (%s) | RU totali: %.2f | Richieste HTTP: %d | Documenti: %d",
        scope,
        hook.total_ru,
        hook.http_requests_count,
        documents_count,
    )

    for resp in hook.responses:
        ru_str = f"{resp.request_charge:.2f}" if resp.request_charge is not None else "n/d"
        if resp.query_metrics:
            logger.info(
                "[Cosmos DB] QUERY_METRICS (%s | http_req=%d | RU=%s): %s",
                scope,
                resp.request_index,
                ru_str,
                resp.query_metrics,
            )
        if resp.index_metrics:
            logger.info(
                "[Cosmos DB] INDEX_METRICS (%s | http_req=%d): %s",
                scope,
                resp.request_index,
                resp.index_metrics,
            )
            issues = detect_suboptimal_index_usage(resp.index_metrics)
            if issues:
                logger.warning(
                    "[Cosmos DB] INDEX_WARNING (%s | http_req=%d): %s",
                    scope,
                    resp.request_index,
                    "; ".join(issues),
                )
