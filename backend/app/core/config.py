"""Parametri applicativi centralizzati, sovrascrivibili tramite variabili d'ambiente."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
load_dotenv(Path(__file__).resolve().parents[3] / ".env")

# Precisione Geohash delle partition key /geoCell (Reports ed Events).
# A 6 caratteri una cella misura circa 1,2 km x 0,6 km all'equatore (~0,9 x 0,6 km a Napoli):
# la cella con le 8 adiacenti copre da sola almeno 600 m; per raggi maggiori
# get_search_geohashes aggiunge altre celle, e /reports/nearby resta gestibile fino a 5 km
# con un numero contenuto di query.
GEOCELL_PRECISION = 6

# Distanza massima (metri) tra due segnalazioni dello stesso Event, per tipo: un problema
# puntuale (buca) ha una distanza breve, uno esteso (coda, meteo) una più ampia.
AGGREGATION_DISTANCE_BY_EVENT = {
    "pothole": 20,
    "vehicle_stopped": 50,
    "accident": 100,
    "roadworks": 150,
    "road_closed": 200,
    "slow_traffic": 300,
    "traffic_jam": 300,
    "weather": 500,
}

# Tentativi di aggiornamento di un Event in caso di conflitto ETag (412) prima di arrendersi.
EVENT_UPDATE_MAX_ATTEMPTS = 5

# Nuove segnalazioni accettate al minuto da ogni replica, da tutti gli utenti insieme.
# Il totale massimo è questo valore per il numero massimo di repliche.
REPORTS_PER_MINUTE = int(os.getenv("REPORTS_PER_MINUTE", "20"))

if REPORTS_PER_MINUTE <= 0:
    raise ValueError("REPORTS_PER_MINUTE deve essere maggiore di zero")

# Chiave che firma l'identità anonima nel cookie: la stessa per tutte le repliche. Cambiarla
# azzera le identità di tutti i browser. Senza chiave il backend non parte.
USER_ID_SECRET = os.getenv("USER_ID_SECRET", "")

if len(USER_ID_SECRET) < 32:
    raise ValueError("USER_ID_SECRET mancante o troppo corta: servono almeno 32 caratteri casuali")

# Cookie solo su HTTPS. "false" solo per lo sviluppo locale in http.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").strip().lower() != "false"

# "true": le nuove segnalazioni vanno nella coda Service Bus invece che direttamente su Cosmos DB.
# Da attivare solo quando è online la Function che legge la coda, altrimenti non vengono salvate.
USE_SERVICE_BUS = os.getenv("USE_SERVICE_BUS", "false").strip().lower() == "true"
SERVICE_BUS_NAMESPACE = os.getenv("SERVICE_BUS_NAMESPACE", "")
REPORTS_QUEUE = os.getenv("REPORTS_QUEUE", "reports-in")

if USE_SERVICE_BUS and not SERVICE_BUS_NAMESPACE:
    raise ValueError("USE_SERVICE_BUS richiede SERVICE_BUS_NAMESPACE (es. nome.servicebus.windows.net)")

# Validità (secondi) di una segnalazione per tipo: TTL Cosmos del Report.
# Un Event resta valido fino a lastReportedAt + la durata del suo tipo.
TTL_BY_EVENT = {
    "slow_traffic": 1800,
    "traffic_jam": 2700,
    "accident": 7200,
    "roadworks": 86400,
    "road_closed": 21600,
    "vehicle_stopped": 3600,
    "weather": 1800,
    # Una buca resta finché non viene riparata: 7 giorni, prolungati da ogni nuova segnalazione
    "pothole": 604800,
}
