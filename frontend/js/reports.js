const API_BASE_URL = "/api";

/**
 * Invia una nuova segnalazione al backend StreetSignal.
 * @param {{ category: string, latitude: number, longitude: number, description: string | null }} payload
 * @returns {Promise<object>} La risposta di conferma dal backend.
 */
async function submitReport(payload) {
  const response = await fetch(`${API_BASE_URL}/reports`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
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
    throw new Error(errorMessage);
  }

  return response.json();
}
