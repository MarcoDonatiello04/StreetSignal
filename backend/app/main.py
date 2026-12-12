
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routes import reports

app = FastAPI(
    title="StreetSignal API",
    description="API per la gestione delle segnalazioni stradali",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    return {"message": "Benvenuto in StreetSignal"}


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(reports.router)
