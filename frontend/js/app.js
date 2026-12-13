const form = document.getElementById("report-form");
const eventTypeSelect = document.getElementById("eventType");
const severitySelect = document.getElementById("severity");
const directionSelect = document.getElementById("direction");
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");
const roadNameInput = document.getElementById("road-name");
const roadSectionInput = document.getElementById("road-section");
const roadKilometerInput = document.getElementById("road-kilometer");
const descriptionInput = document.getElementById("description");
const photoUrlInput = document.getElementById("photo-url");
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

function formatRoad(road) {
  if (!road) {
    return "Nessuna";
  }
  const parts = [
    road.name,
    road.section,
    road.kilometer != null ? `km ${road.kilometer}` : null,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" - ") : "Nessuna";
}

function formatCoordinates(location) {
  if (!location || !Array.isArray(location.coordinates) || location.coordinates.length < 2) {
    return "-";
  }
  const [longitude, latitude] = location.coordinates;
  return `${latitude}, ${longitude}`;
}

function showBackendResponse(data) {
  const report = data.report || data;
  const message = data.message || "Segnalazione salvata con successo";

  responseMessage.textContent = message;
  responseDetails.innerHTML = "";

  const fields = [
    ["ID", report.id],
    ["Tipo evento", report.eventType],
    ["Gravità", report.severity],
    ["Direzione", report.direction],
    ["Coordinate", formatCoordinates(report.location)],
    ["Strada", formatRoad(report.road)],
    ["Descrizione", report.description || "Nessuna"],
    ["Stato", report.status],
    ["TTL", report.ttl != null ? `${report.ttl}s` : "-"],
    ["Creata il", report.createdAt ? new Date(report.createdAt).toLocaleString("it-IT") : "-"],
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
  const photoUrl = photoUrlInput.value.trim();

  const roadName = roadNameInput.value.trim();
  const roadSection = roadSectionInput.value.trim();
  const roadKilometerRaw = roadKilometerInput.value.trim();
  const hasRoad = roadName.length > 0 || roadSection.length > 0 || roadKilometerRaw.length > 0;

  const payload = {
    eventType: eventTypeSelect.value,
    severity: severitySelect.value,
    direction: directionSelect.value || "unknown",
    description: description.length > 0 ? description : null,
    road: hasRoad
      ? {
          name: roadName.length > 0 ? roadName : null,
          section: roadSection.length > 0 ? roadSection : null,
          kilometer: roadKilometerRaw.length > 0 ? Number.parseFloat(roadKilometerRaw) : null,
        }
      : null,
    location: {
      type: "Point",
      coordinates: [longitude, latitude],
    },
    photoUrl: photoUrl.length > 0 ? photoUrl : null,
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
