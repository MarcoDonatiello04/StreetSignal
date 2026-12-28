"""Log applicativi e telemetria verso Application Insights."""
import logging
import os
import traceback

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


def configure_logging() -> None:
    """Rende visibili i log INFO dell'app (RU e Query Metrics comprese).

    Solo il logger "app": a INFO l'SDK Azure registrerebbe gli header di ogni richiesta.
    """
    logging.basicConfig(format="%(levelname)s: %(name)s: %(message)s")
    logging.getLogger("app").setLevel(logging.INFO)


def _hide_query_string(span, scope) -> None:
    """La query string contiene la posizione cercata dall'utente: non va in Application Insights."""
    if span and span.is_recording():
        path = scope["path"]
        span.set_attribute("http.url", path)
        span.set_attribute("http.target", path)


async def _log_server_error(request: Request, exc: HTTPException):
    """Registra la causa dei 5xx, che le route sostituiscono con un messaggio generico."""
    if exc.status_code >= 500:
        cause = exc.__cause__ or exc.__context__ or exc
        # Solo tipo e posizione: il messaggio di un errore Pydantic contiene i dati, userId compreso
        logger.error(
            "%s %s -> %d | %s\n%s",
            request.method, request.url.path, exc.status_code, type(cause).__name__,
            "".join(traceback.format_tb(cause.__traceback__)),
        )
    return await http_exception_handler(request, exc)


def setup_monitoring(app: FastAPI) -> None:
    """Attiva i log e, se c'è APPLICATIONINSIGHTS_CONNECTION_STRING, Application Insights."""
    configure_logging()
    app.add_exception_handler(HTTPException, _log_server_error)

    if not os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        return

    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    configure_azure_monitor(
        logger_name="app",
        # shortcut: tutto tracciato, perché il limite al secondo scarta anche gli errori nelle
        # raffiche; il costo lo ferma il tetto giornaliero di Log Analytics. Abbassare se si raggiunge
        sampling_ratio=1.0,
        enable_live_metrics=False,
        enable_performance_counters=False,
        # azure_sdk: gli URL di Cosmos contengono gli id dei documenti, che per i partecipanti
        # sono gli userId. fastapi: attivato sotto, senza probe e senza query string
        # requests e urllib: li usa solo l'SDK di monitoraggio, che traccerebbe se stesso
        instrumentation_options={
            name: {"enabled": False}
            for name in ("azure_sdk", "fastapi", "requests", "urllib", "urllib3")
        },
    )
    FastAPIInstrumentor.instrument_app(
        app,
        excluded_urls="/health",
        exclude_spans=["receive", "send"],
        server_request_hook=_hide_query_string,
    )
