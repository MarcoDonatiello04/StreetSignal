function getApiBaseUrl() {
  return window.API_BASE_URL || "/api";
}

async function parseErrorMessage(response) {
  let errorMessage = `Errore HTTP ${response.status}`;
  try {
    const errorData = await response.json();
    if (typeof errorData.detail === "string") {
      errorMessage = errorData.detail;
    } else if (Array.isArray(errorData.detail)) {
      errorMessage = errorData.detail
        .map((err) => err.msg || JSON.stringify(err))
        .join("; ");
    }
  } catch {
    // Mantiene il messaggio HTTP di default se il body non è JSON.
  }
  return errorMessage;
}

async function requestJson(path, options = {}) {
  const response = await fetch(`${getApiBaseUrl()}${path}`, options);
  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }
  return response.json();
}

/**
 * Identificativo anonimo del dispositivo, inviato come X-User-Id finché non c'è autenticazione.
 * Lo stesso browser è sempre lo stesso utente: più segnalazioni da qui contano come 1 utente.
 * @returns {string}
 */
function getClientUserId() {
  const key = "streetsignal.userId";
  // ?user=<nome> nell'URL imposta l'utente di questo browser (utile per provare la conferma a 3 utenti)
  const fromUrl = new URLSearchParams(window.location.search).get("user");
  if (fromUrl) {
    localStorage.setItem(key, fromUrl);
  }
  let id = localStorage.getItem(key);
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem(key, id);
  }
  return id;
}

/**
 * Invia una nuova segnalazione al backend StreetSignal conforme a ReportCreate.
 * @param {object} payload
 * @returns {Promise<object>} La risposta di conferma dal backend.
 */
async function submitReport(payload) {
  return requestJson("/reports", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-User-Id": getClientUserId() },
    body: JSON.stringify(payload),
  });
}

// shortcut: la mappa mostra tutti gli Event attivi, quindi le pagine vengono lette tutte
// fino a questo limite; oltre, passare a un caricamento per area visibile o a "Carica altri"
const MAX_LIST_PAGES = 10;

/**
 * Legge una lista paginata ({items, continuationToken}) seguendo il continuation token.
 * @param {string} path
 * @param {URLSearchParams} params
 * @returns {Promise<Array<object>>}
 */
async function fetchAllPages(path, params) {
  const items = [];
  let token = null;
  for (let page = 0; page < MAX_LIST_PAGES; page += 1) {
    const pageParams = new URLSearchParams(params);
    pageParams.set("limit", "100");
    if (token) pageParams.set("continuationToken", token);
    const result = await requestJson(`${path}?${pageParams.toString()}`, {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    items.push(...result.items);
    token = result.continuationToken;
    if (!token) break;
  }
  return items;
}

/**
 * Recupera gli Event aggregati (un marker ciascuno), dal più recente, con filtri opzionali.
 * @param {{eventType?: string, status?: string}} [filters]
 * @returns {Promise<Array<object>>}
 */
async function fetchEvents(filters = {}) {
  const params = new URLSearchParams();
  if (filters.eventType) params.set("eventType", filters.eventType);
  if (filters.status) params.set("status", filters.status);
  return fetchAllPages("/events", params);
}

/**
 * Recupera gli Event entro un raggio (in metri) dalle coordinate indicate.
 * @param {number} latitude
 * @param {number} longitude
 * @param {number} [radius=1000]
 * @returns {Promise<Array<object>>}
 */
async function fetchNearbyEvents(latitude, longitude, radius = 1000) {
  const params = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    radius: String(radius),
  });
  return requestJson(`/events/nearby?${params.toString()}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Recupera una singola segnalazione tramite ID.
 * @param {string} reportId
 * @returns {Promise<object>}
 */
async function fetchReportById(reportId) {
  return requestJson(`/reports/${encodeURIComponent(reportId)}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Recupera le segnalazioni entro un raggio (in metri) dalle coordinate indicate.
 * @param {number} latitude
 * @param {number} longitude
 * @param {number} [radius=1000]
 * @returns {Promise<Array<object>>}
 */
async function fetchNearbyReports(latitude, longitude, radius = 1000) {
  const params = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    radius: String(radius),
  });
  return requestJson(`/reports/nearby?${params.toString()}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Dettaglio aggiornato di un Event (lettura puntuale con la sua geoCell).
 * @param {object} event
 * @returns {Promise<object>}
 */
async function fetchEvent(event) {
  const params = event.geoCell ? `?geoCell=${encodeURIComponent(event.geoCell)}` : "";
  return requestJson(`/events/${encodeURIComponent(event.id)}${params}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Segnalazioni valide di un Event, dalla più recente.
 * @param {object} event
 * @returns {Promise<Array<object>>}
 */
async function fetchEventReports(event) {
  const params = event.geoCell ? `?geoCell=${encodeURIComponent(event.geoCell)}` : "";
  return requestJson(`/events/${encodeURIComponent(event.id)}/reports${params}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Elimina (ritira) una propria segnalazione: il backend ricalcola l'Event o lo rimuove.
 * @param {string} reportId
 * @returns {Promise<object>}
 */
async function withdrawReport(reportId) {
  return requestJson(`/reports/${encodeURIComponent(reportId)}/withdraw`, {
    method: "POST",
    headers: { Accept: "application/json", "X-User-Id": getClientUserId() },
  });
}
