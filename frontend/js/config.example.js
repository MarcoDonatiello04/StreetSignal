/**
 * Configurazione locale temporanea per StreetSignal (SOLO SVILUPPO LOCALE).
 *
 * Istruzioni:
 * 1. Copia questo file in `frontend/js/config.local.js`.
 * 2. Inserisci la tua Azure Maps Subscription Key temporanea al posto del segnaposto.
 * 3. NON committare `config.local.js` e NON usarlo in produzione.
 *
 * Nota: In produzione (Azure Container Apps), l'autenticazione Azure Maps
 * dovrà essere gestita tramite Microsoft Entra ID / token endpoint dedicato.
 */
window.STREETSIGNAL_CONFIG = {
  azureMapsSubscriptionKey: "YOUR_AZURE_MAPS_SUBSCRIPTION_KEY",
};

// Opzionale in locale se il backend FastAPI gira su una porta separata (es. uvicorn su :8000):
// window.API_BASE_URL = "http://localhost:8000";
