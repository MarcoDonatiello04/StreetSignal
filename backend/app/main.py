
import asyncio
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
from app.database.cosmos import check_cosmos, close_cosmos, start_cosmos
from app.services.maps_service import close_maps_session, start_maps_session
from app.services.report_queue import close_report_queue, start_report_queue


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_azure_maps_auth()
    start_maps_session()
    start_cosmos()
    start_report_queue()
    # In background: un guasto di Cosmos finisce nei log senza ritardare o bloccare l'avvio
    cosmos_check = asyncio.create_task(check_cosmos())
    try:
        yield
    finally:
        cosmos_check.cancel()
        await close_report_queue()
        await close_cosmos()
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


# Prontezza: solo se il backend può ricevere richieste. Cosmos non va controllato qui, perché un
# suo guasto toglierebbe dal traffico anche /maps/token, che non lo usa.
@app.get("/health/readiness")
def readiness():
    return {"status": "Backend is ready"}


# Diagnostica del database (non è una probe): da controllare dopo ogni deploy
@app.get("/health/db")
async def health_db():
    if not await check_cosmos():
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "Database connection is unavailable"}
        )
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

