# Function delle segnalazioni

Legge `reports-in` (sessioni per zona) e salva su Cosmos DB con la logica di `backend/app`.

| Esito | Cosa succede al messaggio |
| --- | --- |
| Salvata, già salvata o già scaduta | completato |
| Dati non validi | dead-letter, motivo `InvalidReport` |
| Errore temporaneo | attesa di 15, 30, 60, 120 s e nuovo tentativo; al quinto fallimento dead-letter |

## Prova in locale

Servono Azure Functions Core Tools, Azurite, Python 3.13 e `az login`. Usa la coda e Cosmos reali.

```bash
rsync -a --delete --exclude __pycache__ backend/app/ functions/report_processor/app/
```

Poi, da questa cartella, con `requirements.txt` installato in un ambiente Python 3.13 e
`azurite` avviato, crea `local.settings.json` (escluso da Git) e lancia `func start`:

```json
{
  "IsEncrypted": false,
  "Values": {
    "FUNCTIONS_WORKER_RUNTIME": "python",
    "AzureWebJobsStorage": "UseDevelopmentStorage=true",
    "ServiceBusConnection__fullyQualifiedNamespace": "sb-streetsignal.servicebus.windows.net",
    "COSMOS_ENDPOINT": "...",
    "COSMOS_DATABASE": "...",
    "COSMOS_CONTAINER": "...",
    "COSMOS_EVENTS_DATABASE": "..."
  }
}
```

La copia di `app` va rifatta anche prima di ogni deploy. Per i messaggi in dead-letter:
`functions/replay_dead_letter.py`.
