
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.routes import events, maps, reports
from app.core.azure_maps_auth import close_azure_maps_auth, start_azure_maps_auth
from app.database.cosmos import connect_to_cosmos, close_cosmos, get_container


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_azure_maps_auth()
    try:
        await connect_to_cosmos()
        yield
        await close_cosmos()
    finally:
        await close_azure_maps_auth()


app = FastAPI(
    title="StreetSignal API",
    description="API per la gestione delle segnalazioni stradali",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    # Origini ammesse separate da virgola (es. l'URL del frontend in produzione); default tutte
    allow_origins=[o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "*").split(",") if o.strip()],
    allow_credentials=False,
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
    """Verifica la connessione a Cosmos DB e restituisce 503 in caso di errore."""
    try:
        container = get_container()
        await container.read()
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


app.include_router(reports.router)
app.include_router(events.router)
app.include_router(maps.router)

