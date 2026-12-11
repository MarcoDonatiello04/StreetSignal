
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


app.include_router(reports.router)
