"""Rimanda in coda le segnalazioni finite nella dead-letter di reports-in.

Da usare dopo aver corretto la causa, con il ruolo Azure Service Bus Data Owner e "az login":
    python functions/replay_dead_letter.py                elenca i messaggi, senza toccarli
    python functions/replay_dead_letter.py ID [ID ...]    rimanda quelli indicati (reportId)
    python functions/replay_dead_letter.py --all          li rimanda tutti
Una segnalazione la cui durata è già finita viene poi scartata dalla Function.
"""
import argparse
import os
from datetime import timedelta
from uuid import uuid4

from azure.identity import DefaultAzureCredential
from azure.servicebus import ServiceBusClient, ServiceBusMessage, ServiceBusSubQueue

NAMESPACE = os.getenv("SERVICE_BUS_NAMESPACE", "sb-streetsignal.servicebus.windows.net")
QUEUE = os.getenv("REPORTS_QUEUE", "reports-in")


def copy_message(message) -> ServiceBusMessage:
    """Stesso contenuto e stessa zona, MessageId nuovo: con il vecchio sembrerebbe un doppione."""
    return ServiceBusMessage(
        b"".join(message.body),
        content_type=message.content_type,
        subject=message.subject,
        message_id=str(uuid4()),
        correlation_id=message.correlation_id,
        session_id=message.session_id,
        time_to_live=timedelta(minutes=10),
    )


def list_messages(receiver) -> None:
    messages, start = [], 0
    while page := receiver.peek_messages(100, sequence_number=start):
        messages += page
        start = page[-1].sequence_number + 1
    for m in messages:
        print(m.correlation_id, m.enqueued_time_utc, m.dead_letter_reason, m.dead_letter_error_description, sep=" | ")
    print(f"{len(messages)} messaggi nella dead-letter")


def replay(receiver, sender, report_ids: set[str] | None) -> int:
    """Rimanda i messaggi scelti (None = tutti) e restituisce quanti."""
    sent, skipped = set(), []
    while messages := receiver.receive_messages(20, max_wait_time=5):
        for m in messages:
            # Una sola volta ciascuna: se la causa non è corretta, il messaggio torna subito qui
            if m.correlation_id in sent or (report_ids is not None and m.correlation_id not in report_ids):
                skipped.append(m)  # restituito alla fine, altrimenti verrebbe riletto subito
                continue
            # Prima la copia, poi l'originale: un'interruzione non perde la segnalazione
            sender.send_messages(copy_message(m))
            receiver.complete_message(m)
            sent.add(m.correlation_id)
            print("rimandata", m.correlation_id)
    for m in skipped:
        receiver.abandon_message(m)
    return len(sent)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("report_ids", nargs="*", metavar="ID")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    with DefaultAzureCredential() as credential, ServiceBusClient(NAMESPACE, credential) as client:
        with client.get_queue_receiver(QUEUE, sub_queue=ServiceBusSubQueue.DEAD_LETTER) as receiver:
            if not args.report_ids and not args.all:
                return list_messages(receiver)
            with client.get_queue_sender(QUEUE) as sender:
                sent = replay(receiver, sender, None if args.all else set(args.report_ids))
    print(f"{sent} segnalazioni rimandate in coda")


if __name__ == "__main__":
    main()
