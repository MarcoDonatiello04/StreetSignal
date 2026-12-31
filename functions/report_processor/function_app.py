"""Legge le segnalazioni dalla coda e le salva su Cosmos DB con la stessa logica del backend.

Il pacchetto `app` è backend/app, copiato qui prima dell'avvio (vedi README.md).
"""
import asyncio
import logging

import azure.functions as func
import azurefunctions.extensions.bindings.servicebus as servicebus
from pydantic import ValidationError

from app.database import cosmos
from app.schemas.report import QueuedReport
from app.services.event_association_service import process_queued_report

logger = logging.getLogger("app.report_processor")
# A INFO l'SDK Azure registra gli URL di Cosmos, che contengono gli id degli utenti
logging.getLogger("azure").setLevel(logging.WARNING)

# Attesa prima di restituire il messaggio alla coda, che lo riconsegna subito; al quinto fallimento
# la coda lo sposta nella dead-letter. In host.json ogni attesa deve stare sotto functionTimeout, e
# maxAutoLockRenewalDuration deve coprire più messaggi: conta da quando si prende la zona
RETRY_DELAYS_S = (15, 30, 60, 120)

app = func.FunctionApp()


async def handle_message(
    message: servicebus.ServiceBusReceivedMessage,
    actions: servicebus.ServiceBusMessageActions,
) -> None:
    """Ritorno normale: messaggio completato. Eccezione: messaggio restituito alla coda."""
    try:
        queued = QueuedReport.model_validate_json(b"".join(message.body))
    except ValidationError as error:
        # Riprovare non serve. Solo campo e tipo di errore: i valori sono dati dell'utente
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in error.errors(include_input=False)
        )[:1000]
        logger.error("Messaggio %s non valido, spostato nella dead-letter: %s", message.message_id, problems)
        actions.deadletter(
            message, deadletter_reason="InvalidReport", deadletter_error_description=problems
        )
        return

    if cosmos.client is None:
        cosmos.start_cosmos()  # un solo client per istanza, riusato da tutti i messaggi
    try:
        await process_queued_report(queued)
    except Exception as error:
        attempt = message.delivery_count  # Functions conta da 1, l'SDK Python da 0
        logger.warning(
            "Segnalazione %s non salvata (tentativo %d): %s",
            queued.reportId, attempt, type(error).__name__,
        )
        if attempt <= len(RETRY_DELAYS_S):
            await asyncio.sleep(RETRY_DELAYS_S[attempt - 1])
        raise


@app.service_bus_queue_trigger(
    arg_name="message",
    queue_name="reports-in",
    connection="ServiceBusConnection",
    is_sessions_enabled=True,
)
async def process_report(
    message: servicebus.ServiceBusReceivedMessage,
    message_actions: servicebus.ServiceBusMessageActions,
):
    await handle_message(message, message_actions)
