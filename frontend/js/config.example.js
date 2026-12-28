/**
 * Configurazione locale per StreetSignal (SOLO SVILUPPO LOCALE).
 *
 * Copia questo file in `frontend/js/config.local.js` (escluso da Git e da Docker).
 *
 * Azure Maps non usa più una chiave nel frontend: la mappa riceve un token
 * Microsoft Entra ID dal backend (GET /maps/token).
 */

// Necessario in locale se il backend FastAPI gira su una porta separata (es. uvicorn su :8000):
// stesso nome host della pagina, altrimenti il browser non invia il cookie dell'identità.
// window.API_BASE_URL = `http://${location.hostname}:8000`;
