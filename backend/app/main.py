
from fastapi import FastAPI
from app.routes import reports

app = FastAPI(
    title="StreetSignal API",
    description="API per la gestione delle segnalazioni stradali",
    version="1.0.0"
)


@app.get("/")
def home():
    return {"message": "Benvenuto in StreetSignal"}


@app.get("/health")
def health():
    return {"status": "ok"}

#Definizione dell'endpoint per il controllo dello stato di salute dell'applicazione
@app.get("/health/liveness")
def liveness():
    return {"status": "alive"}

#Definizione dell'endpoint per il controllo dello stato di prontezza dell'applicazione
@app.get("/health/readiness")
def readiness():
    return {"status": "ready"}


app.include_router(reports.router)
