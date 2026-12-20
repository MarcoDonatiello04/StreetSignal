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

/**
 * Recupera la lista delle segnalazioni dal backend StreetSignal.
 * @returns {Promise<Array<object>>}
 */
async function fetchReports() {
  return requestJson("/reports", {
    method: "GET",
    headers: { Accept: "application/json" },
  });
}

/**
 * Recupera gli Event aggregati (un marker ciascuno), con filtri opzionali.
 * @param {{eventType?: string, status?: string}} [filters]
 * @returns {Promise<Array<object>>}
 */
async function fetchEvents(filters = {}) {
  const params = new URLSearchParams();
  if (filters.eventType) params.set("eventType", filters.eventType);
  if (filters.status) params.set("status", filters.status);
  const query = params.toString();
  return requestJson(`/events${query ? `?${query}` : ""}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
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
