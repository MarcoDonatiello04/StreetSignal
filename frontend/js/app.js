const form = document.getElementById("report-form");
const eventTypeSelect = document.getElementById("eventType");
const severitySelect = document.getElementById("severity");
const directionSelect = document.getElementById("direction");
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");
const roadNameInput = document.getElementById("road-name");
const descriptionInput = document.getElementById("description");
const photoUrlInput = document.getElementById("photo-url");
const geoBtn = document.getElementById("geo-btn");
const submitBtn = document.getElementById("submit-btn");
const statusBox = document.getElementById("form-status");
const responseBox = document.getElementById("backend-response");
const responseMessage = document.getElementById("response-message");
const responseDetails = document.getElementById("response-details");
const refreshReportsBtn = document.getElementById("refresh-reports-btn");
const reportsStatusBox = document.getElementById("reports-status");
const reportsList = document.getElementById("reports-list");
const nearbyForm = document.getElementById("nearby-form");
const nearbyLatInput = document.getElementById("nearby-latitude");
const nearbyLonInput = document.getElementById("nearby-longitude");
const nearbyRadiusInput = document.getElementById("nearby-radius");
const nearbyGeoBtn = document.getElementById("nearby-geo-btn");
const nearbySubmitBtn = document.getElementById("nearby-submit-btn");
const nearbyStatusBox = document.getElementById("nearby-status");
const nearbyList = document.getElementById("nearby-list");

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
  return road && road.name ? road.name : "Nessuna";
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
    ["GeoCell", report.geoCell || "-"],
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

  const payload = {
    eventType: eventTypeSelect.value,
    severity: severitySelect.value,
    direction: directionSelect.value || "unknown",
    description: description.length > 0 ? description : null,
    road: roadName.length > 0 ? { name: roadName } : null,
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
    await loadReports();
  } catch (error) {
    showStatus(`Errore durante l'invio: ${error.message}`, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Invia segnalazione";
  }
});

function showBoxStatus(box, message, type) {
  box.textContent = message;
  box.className = `status ${type}`;
  box.hidden = false;
}

function clearBoxStatus(box) {
  box.hidden = true;
  box.textContent = "";
  box.className = "status";
}

function renderReportList(container, reports, emptyMessage, preserveOrder = false) {
  container.innerHTML = "";

  if (!Array.isArray(reports) || reports.length === 0) {
    const empty = document.createElement("p");
    empty.className = "reports-empty";
    empty.textContent = emptyMessage;
    container.appendChild(empty);
    return;
  }

  const items = preserveOrder
    ? reports
    : [...reports].sort((a, b) => {
        const timeA = a.createdAt ? new Date(a.createdAt).getTime() : 0;
        const timeB = b.createdAt ? new Date(b.createdAt).getTime() : 0;
        return timeB - timeA;
      });

  for (const report of items) {
    const item = document.createElement("article");
    item.className = "report-item";

    const header = document.createElement("div");
    header.className = "report-item-header";

    const title = document.createElement("strong");
    title.textContent = report.eventType || "Segnalazione";

    const badge = document.createElement("span");
    badge.className = `badge badge-${report.severity || "low"}`;
    badge.textContent = report.severity || "-";

    header.append(title, badge);
    item.appendChild(header);

    if (report.road && report.road.name) {
      const road = document.createElement("p");
      road.className = "report-road";
      road.textContent = report.road.name;
      item.appendChild(road);
    }

    if (report.description) {
      const desc = document.createElement("p");
      desc.className = "report-desc";
      desc.textContent = report.description;
      item.appendChild(desc);
    }

    const meta = document.createElement("p");
    meta.className = "report-meta";
    const coords = formatCoordinates(report.location);
    const created = report.createdAt
      ? new Date(report.createdAt).toLocaleString("it-IT")
      : "-";
    meta.textContent = `${coords} · geoCell: ${report.geoCell || "-"} · ${created}`;
    item.appendChild(meta);

    container.appendChild(item);
  }
}

async function loadReports() {
  clearBoxStatus(reportsStatusBox);
  refreshReportsBtn.disabled = true;
  refreshReportsBtn.textContent = "Caricamento...";

  try {
    const reports = await fetchReports();
    renderReportList(reportsList, reports, "Nessuna segnalazione presente.");
  } catch (error) {
    showBoxStatus(reportsStatusBox, `Errore durante il recupero: ${error.message}`, "error");
  } finally {
    refreshReportsBtn.disabled = false;
    refreshReportsBtn.textContent = "Aggiorna";
  }
}

nearbyGeoBtn.addEventListener("click", () => {
  if (!navigator.geolocation) {
    showBoxStatus(nearbyStatusBox, "Geolocalizzazione non supportata dal browser.", "error");
    return;
  }

  clearBoxStatus(nearbyStatusBox);
  nearbyGeoBtn.disabled = true;
  nearbyGeoBtn.textContent = "Rilevamento...";

  navigator.geolocation.getCurrentPosition(
    (position) => {
      nearbyLatInput.value = position.coords.latitude.toFixed(6);
      nearbyLonInput.value = position.coords.longitude.toFixed(6);
      nearbyGeoBtn.disabled = false;
      nearbyGeoBtn.textContent = "Usa la mia posizione";
    },
    () => {
      showBoxStatus(nearbyStatusBox, "Impossibile ottenere la posizione attuale.", "error");
      nearbyGeoBtn.disabled = false;
      nearbyGeoBtn.textContent = "Usa la mia posizione";
    }
  );
});

nearbyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearBoxStatus(nearbyStatusBox);

  if (!nearbyForm.reportValidity()) {
    return;
  }

  const latitude = Number.parseFloat(nearbyLatInput.value);
  const longitude = Number.parseFloat(nearbyLonInput.value);
  const radius = Number.parseFloat(nearbyRadiusInput.value);

  nearbySubmitBtn.disabled = true;
  nearbySubmitBtn.textContent = "Ricerca...";

  try {
    const reports = await fetchNearbyReports(latitude, longitude, radius);
    renderReportList(
      nearbyList,
      reports,
      `Nessuna segnalazione trovata entro ${radius} m.`,
      true
    );
    showBoxStatus(
      nearbyStatusBox,
      `Trovate ${reports.length} segnalazioni entro ${radius} m (ordinate dalla più vicina).`,
      "success"
    );
  } catch (error) {
    showBoxStatus(nearbyStatusBox, `Errore durante la ricerca: ${error.message}`, "error");
  } finally {
    nearbySubmitBtn.disabled = false;
    nearbySubmitBtn.textContent = "Cerca nelle vicinanze";
  }
});

refreshReportsBtn.addEventListener("click", loadReports);
loadReports();
