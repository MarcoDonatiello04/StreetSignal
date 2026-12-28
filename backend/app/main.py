
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.routes import events, maps, reports
from app.core.azure_maps_auth import (
    AzureMapsAuthError,
    close_azure_maps_auth,
    get_azure_maps_token,
    start_azure_maps_auth,
)
from app.core.monitoring import setup_monitoring
from app.database.cosmos import CONTAINER_NAMES, connect_to_cosmos, close_cosmos, get_container
from app.services.maps_service import close_maps_session, start_maps_session


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_azure_maps_auth()
    start_maps_session()
    try:
        await connect_to_cosmos()
        yield
        await close_cosmos()
    finally:
        await close_maps_session()
        await close_azure_maps_auth()


app = FastAPI(
    title="StreetSignal API",
    description="API per la gestione delle segnalazioni stradali",
    version="1.0.0",
    lifespan=lifespan
)

setup_monitoring(app)

app.add_middleware(
    CORSMiddleware,
    # In produzione il sito chiama /api sul proprio dominio e CORS non serve. In locale sito e
    # backend stanno su porte diverse; altre origini vanno elencate separate da virgola
    allow_origins=[o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()],
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    return {"message": "Benvenuto in StreetSignal"}


@app.get("/health")
def health():
    return {"status": "backend is ok"}


# Definizione dell'endpoint per il controllo dello stato di salute dell'applicazione
@app.get("/health/liveness")
def liveness():
    return {"status": "backend is alive"}


async def _check_database() -> JSONResponse | None:
    """Verifica che i container usati dall'app (Reports, Events, EventParticipants) siano
    raggiungibili e restituisce 503 in caso di errore."""
    try:
        for name in CONTAINER_NAMES:
            await get_container(name).read()
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "Database connection is unavailable"}
        )
    return None


# Definizione dell'endpoint per il controllo dello stato di prontezza dell'applicazione
@app.get("/health/readiness")
async def readiness():
    error_response = await _check_database()
    if error_response is not None:
        return error_response
    return {"status": "Backend is ready"}


# Definizione dell'endpoint per il controllo dello stato di connessione al database
@app.get("/health/db")
async def health_db():
    error_response = await _check_database()
    if error_response is not None:
        return error_response
    return {"status": "Database connection is healthy"}


# Diagnostica di Azure Maps: verifica che il backend ottenga il token Entra ID. Non è una
# probe: Azure Maps è una dipendenza esterna non critica e non deve togliere la replica dal traffico.
@app.get("/health/maps")
async def health_maps():
    try:
        await get_azure_maps_token()
    except AzureMapsAuthError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "Azure Maps authentication is unavailable"}
        )
    return {"status": "Azure Maps authentication is healthy"}


app.include_router(reports.router)
app.include_router(events.router)
app.include_router(maps.router)

