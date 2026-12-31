"""Invio delle nuove segnalazioni alla coda Service Bus, da cui verranno salvate su Cosmos DB."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from azure.identity.aio import DefaultAzureCredential
from azure.servicebus import ServiceBusMessage
from azure.servicebus.aio import ServiceBusClient, ServiceBusSender

from app.core.config import REPORTS_QUEUE, SERVICE_BUS_NAMESPACE, USE_SERVICE_BUS
from app.schemas.report import QueuedReport, ReportCreate
from app.services.reports_service import compute_geo_cell

logger = logging.getLogger(__name__)

# Oltre questo tempo l'utente riceve un errore e può riprovare
SEND_TIMEOUT_S = 10

# Attesa massima in coda: oltre, Service Bus sposta il messaggio nella dead-letter.
# Non è la durata della segnalazione sulla mappa, che resta TTL_BY_EVENT
MESSAGE_TTL = timedelta(minutes=10)

_credential: DefaultAzureCredential | None = None
_client: ServiceBusClient | None = None
_sender: ServiceBusSender | None = None
# Un sender asincrono non può essere usato da più richieste contemporaneamente
_send_lock = asyncio.Lock()


def start_report_queue() -> None:
    """Prepara l'unico sender dell'app, senza chiamate di rete: si collega al primo invio."""
    global _credential, _client, _sender
    if not USE_SERVICE_BUS:
        return
    # Su Azure usa la Managed Identity indicata da AZURE_CLIENT_ID, in locale "az login"
    _credential = DefaultAzureCredential()
    _client = ServiceBusClient(SERVICE_BUS_NAMESPACE, _credential)
    _sender = _client.get_queue_sender(REPORTS_QUEUE)


async def close_report_queue() -> None:
    """Chiude sender, client e credenziale quando l'applicazione termina."""
    global _credential, _client, _sender
    if _client is not None:
        await _sender.close()
        await _client.close()
        await _credential.close()
        _credential = _client = _sender = None


def build_report_message(queued: QueuedReport) -> ServiceBusMessage:
    """Messaggio per la coda: corpo JSON e proprietà usate da Service Bus."""
    longitude, latitude = queued.report.location.coordinates
    return ServiceBusMessage(
        queued.model_dump_json(),
        content_type="application/json",
        subject="ReportCreated",
        # Stesso id a ogni nuovo tentativo dell'SDK: la coda scarta i doppioni
        message_id=queued.reportId,
        # Una richiesta produce un solo messaggio, quindi lo stesso id la segue anche nei log
        correlation_id=queued.reportId,
        # Le segnalazioni della stessa zona vengono elaborate una alla volta, in ordine
        session_id=compute_geo_cell(longitude, latitude),
        time_to_live=MESSAGE_TTL,
    )


async def enqueue_report(data: ReportCreate, user_id: str) -> str:
    """Mette una segnalazione in coda e restituisce il reportId con cui verrà salvata."""
    if _sender is None:
        raise RuntimeError("Service Bus non è stato inizializzato.")
    queued = QueuedReport(
        reportId=str(uuid4()),
        userId=user_id,
        createdAt=datetime.now(timezone.utc),
        report=data,
    )
    try:
        async with _send_lock:
            await _sender.send_messages(build_report_message(queued), timeout=SEND_TIMEOUT_S)
    except Exception as error:
        logger.error("Segnalazione %s non messa in coda: %s", queued.reportId, type(error).__name__)
        raise
    logger.info("Segnalazione %s messa in coda", queued.reportId)
    return queued.reportId
