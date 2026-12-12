const form = document.getElementById("report-form");
const categorySelect = document.getElementById("category");
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");
const descriptionInput = document.getElementById("description");
const geoBtn = document.getElementById("geo-btn");
const submitBtn = document.getElementById("submit-btn");
const statusBox = document.getElementById("form-status");
const responseBox = document.getElementById("backend-response");
const responseMessage = document.getElementById("response-message");
const responseDetails = document.getElementById("response-details");

function showStatus(message, type) {
  statusBox.textContent = message;
  statusBox.className = `status ${type}`;
  statusBox.hidden = false;
}

function clearStatus() {
  statusBox.hidden = true;
  statusBox.textContent = "";
  statusBox.className = "status";
}

function showBackendResponse(data) {
  const report = data.report || data;
  const message = data.message || "Segnalazione ricevuta con successo";

  responseMessage.textContent = message;
  responseDetails.innerHTML = "";

  const fields = [
    ["ID", report.id],
    ["Categoria", report.category],
    ["Coordinate", `${report.latitude}, ${report.longitude}`],
    ["Descrizione", report.description || "Nessuna"],
    ["Ricevuta il", report.created_at ? new Date(report.created_at).toLocaleString("it-IT") : "-"],
  ];

  for (const [label, value] of fields) {
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = value ?? "-";
    responseDetails.append(dt, dd);
  }

  responseBox.hidden = false;
}

function clearBackendResponse() {
  responseBox.hidden = true;
  responseMessage.textContent = "";
  responseDetails.innerHTML = "";
}

geoBtn.addEventListener("click", () => {
  if (!navigator.geolocation) {
    showStatus("Geolocalizzazione non supportata dal browser.", "error");
    return;
  }

  clearStatus();
  geoBtn.disabled = true;
  geoBtn.textContent = "Rilevamento...";

  navigator.geolocation.getCurrentPosition(
    (position) => {
      latitudeInput.value = position.coords.latitude.toFixed(6);
      longitudeInput.value = position.coords.longitude.toFixed(6);
      geoBtn.disabled = false;
      geoBtn.textContent = "Usa la mia posizione";
    },
    () => {
      showStatus("Impossibile ottenere la posizione attuale.", "error");
      geoBtn.disabled = false;
      geoBtn.textContent = "Usa la mia posizione";
    }
  );
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearStatus();
  clearBackendResponse();

  if (!form.reportValidity()) {
    return;
  }

  const latitude = Number.parseFloat(latitudeInput.value);
  const longitude = Number.parseFloat(longitudeInput.value);
  const description = descriptionInput.value.trim();

  const payload = {
    category: categorySelect.value,
    latitude,
    longitude,
    description: description.length > 0 ? description : null,
  };

  submitBtn.disabled = true;
  submitBtn.textContent = "Invio in corso...";

  try {
    const data = await submitReport(payload);
    showBackendResponse(data);
    form.reset();
  } catch (error) {
    showStatus(`Errore durante l'invio: ${error.message}`, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Invia segnalazione";
  }
});
