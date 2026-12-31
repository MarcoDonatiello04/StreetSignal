const form = document.getElementById("report-form");
const latitudeInput = document.getElementById("latitude");
const longitudeInput = document.getElementById("longitude");
const roadNameInput = document.getElementById("road-name");
const descriptionInput = document.getElementById("description");
const geoBtn = document.getElementById("geo-btn");
const submitBtn = document.getElementById("submit-btn");
const statusBox = document.getElementById("form-status");
const refreshReportsBtn = document.getElementById("refresh-reports-btn");
const reportsStatusBox = document.getElementById("reports-status");
const reportsList = document.getElementById("reports-list");
const reportsCountBadge = document.getElementById("reports-count");
const nearbyForm = document.getElementById("nearby-form");
const nearbyLatInput = document.getElementById("nearby-latitude");
const nearbyLonInput = document.getElementById("nearby-longitude");
const nearbyRadiusInput = document.getElementById("nearby-radius");
const nearbyGeoBtn = document.getElementById("nearby-geo-btn");
const nearbyMapCenterBtn = document.getElementById("nearby-map-center-btn");
const nearbySubmitBtn = document.getElementById("nearby-submit-btn");
const nearbyStatusBox = document.getElementById("nearby-status");
const nearbyList = document.getElementById("nearby-list");

const sidebar = document.getElementById("sidebar");
const sidebarToggleBtn = document.getElementById("sidebar-toggle");
const mobileSidebarOpenBtn = document.getElementById("mobile-sidebar-open");
const tabButtons = document.querySelectorAll(".tab-btn[data-tab]");
const tabPanels = {
  reports: document.getElementById("tab-panel-reports"),
  nearby: document.getElementById("tab-panel-nearby"),
};
const newReportSheet = document.getElementById("new-report-sheet");
const newReportOpenBtn = document.getElementById("new-report-open");
const sheetCloseBtn = document.getElementById("sheet-close");
const severityFilterChips = document.querySelectorAll(".filter-chip[data-severity-filter]");
const styleButtons = document.querySelectorAll(".style-btn[data-style]");
const toggle3DBtn = document.getElementById("toggle-3d-btn");
const map3DControls = document.getElementById("map-3d-controls");
const mapPitchRange = document.getElementById("map-pitch-range");
const mapPitchValue = document.getElementById("map-pitch-value");
const mapRotateLeftBtn = document.getElementById("map-rotate-left-btn");
const mapRotateRightBtn = document.getElementById("map-rotate-right-btn");
const mapReset2DBtn = document.getElementById("map-reset-2d-btn");
const mapLocateBtn = document.getElementById("map-locate-btn");
const mapFitBtn = document.getElementById("map-fit-btn");
const mapSearchInput = document.getElementById("map-search-input");
const mapSearchClearBtn = document.getElementById("map-search-clear");
const mapSearchLocateBtn = document.getElementById("map-search-locate");
const mapSearchDropdown = document.getElementById("map-search-dropdown");
const roadNameClearBtn = document.getElementById("road-name-clear");
const roadNameDropdown = document.getElementById("road-name-dropdown");

const REFRESH_INTERVAL_MS = 60_000;

const EVENT_TYPE_LABELS = {
  accident: "Incidente",
  traffic_jam: "Coda / Traffico bloccato",
  slow_traffic: "Rallentamento",
  pothole: "Buca",
  roadworks: "Lavori in corso",
  road_closed: "Strada chiusa",
  vehicle_stopped: "Veicolo fermo",
  weather: "Meteo avverso",
};

const SEVERITY_LABELS = {
  high: "Alta",
  medium: "Media",
  low: "Bassa",
};

let allReports = [];
let activeSeverityFilter = "all";
let activeTab = "reports";
let selectedReportId = null;
let isFetchingReports = false;
let lastFetchTimestamp = 0; // 0 = eventi mai caricati: "nessun evento" non si può ancora dire
let lastFetchFailed = false;
let lastRenderedSignature = null;
let refreshTimerId = null;

function showStatus(message, type) {
  statusBox.textContent = message;
  statusBox.className = `status ${type}`;
  statusBox.hidden = false;
  // Sta sotto il pulsante: senza scorrere può restare fuori dal pannello
  statusBox.scrollIntoView({ block: "nearest" });
}

function clearStatus() {
  statusBox.hidden = true;
  statusBox.textContent = "";
  statusBox.className = "status";
}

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

function getFilteredReports() {
  if (activeSeverityFilter === "all") {
    return allReports;
  }
  return allReports.filter((report) => report.severity === activeSeverityFilter);
}

function computeListSignature(reports) {
  if (!Array.isArray(reports) || reports.length === 0) {
    return `${activeSeverityFilter}:${lastFetchTimestamp ? "empty" : "not-loaded"}`;
  }
  const itemsKey = reports
    .map((r) => `${r?.id || ""}|${r?.severity || ""}|${r?.status || ""}|${r?.reportCount || ""}|${r?.lastReportedAt || ""}`)
    .sort()
    .join(";");
  return `${activeSeverityFilter}:${itemsKey}`;
}

function updateReportsView(forceRender = false) {
  const filtered = getFilteredReports();
  const nextSignature = computeListSignature(filtered);

  if (reportsCountBadge) {
    reportsCountBadge.textContent = lastFetchTimestamp ? String(allReports.length) : "–";
  }
  // Visibile anche a pannello ridotto
  const confirmedCount = allReports.filter((r) => r.status === "confirmed").length;
  document.getElementById("browse-summary").textContent = lastFetchTimestamp
    ? `${allReports.length} ${allReports.length === 1 ? "evento attivo" : "eventi attivi"} · ${lastFetchFailed ? "non aggiornati" : `${confirmedCount} confermati`}`
    : "Eventi non caricati";

  if (forceRender || nextSignature !== lastRenderedSignature) {
    lastRenderedSignature = nextSignature;
    renderReportList(
      reportsList,
      filtered,
      !lastFetchTimestamp
        ? "Eventi non caricati."
        : activeSeverityFilter === "all"
        ? "Nessuna segnalazione presente."
        : "Nessuna segnalazione per la gravità selezionata."
    );
  }

  if (window.StreetSignalMap && activeTab !== "nearby") {
    window.StreetSignalMap.setReports(filtered);
  }
}

function selectReportOnMap(report, cardElement) {
  selectedReportId = report.id || null;
  document.querySelectorAll(".report-item.is-selected").forEach((el) => {
    el.classList.remove("is-selected");
  });
  if (cardElement) {
    cardElement.classList.add("is-selected");
  }
  if (window.StreetSignalMap) {
    window.StreetSignalMap.focusReport(report);
  }
}

function formatDistance(meters) {
  return meters >= 1000 ? `${(meters / 1000).toLocaleString("it-IT", { maximumFractionDigits: 1 })} km` : `${Math.round(meters)} m`;
}

function distanceMeters(from, location) {
  const [lon, lat] = location.coordinates;
  const rad = Math.PI / 180;
  const dLat = (lat - from.latitude) * rad;
  const dLon = (lon - from.longitude) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(from.latitude * rad) * Math.cos(lat * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(h));
}

const relativeTime = new Intl.RelativeTimeFormat("it-IT", { numeric: "auto" });
function formatRelativeTime(isoDate) {
  const seconds = (new Date(isoDate).getTime() - Date.now()) / 1000;
  const units = [["day", 86400], ["hour", 3600], ["minute", 60]];
  for (const [unit, size] of units) {
    if (Math.abs(seconds) >= size) return relativeTime.format(Math.round(seconds / size), unit);
  }
  return "adesso";
}

function createChip(text, className = "") {
  const chip = document.createElement("span");
  chip.className = `meta-chip ${className}`.trim();
  chip.textContent = text;
  return chip;
}

function renderReportList(container, reports, emptyMessage, preserveOrder = false, origin = null) {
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
        const timeA = new Date(a.lastReportedAt || a.createdAt || 0).getTime();
        const timeB = new Date(b.lastReportedAt || b.createdAt || 0).getTime();
        return timeB - timeA;
      });

  for (const report of items) {
    const sevKey = report.severity || "low";
    const item = document.createElement("article");
    item.className = `report-item sev-${sevKey}`;
    item.tabIndex = 0;
    if (selectedReportId && report.id === selectedReportId) {
      item.classList.add("is-selected");
    }

    const header = document.createElement("div");
    header.className = "report-item-header";

    const title = document.createElement("strong");
    title.textContent = EVENT_TYPE_LABELS[report.eventType] || report.eventType || "Segnalazione";

    const badge = document.createElement("span");
    badge.className = `badge badge-${sevKey}`;
    badge.textContent = SEVERITY_LABELS[sevKey] || sevKey;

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

    const meta = document.createElement("div");
    meta.className = "report-meta";
    if (report.status) {
      const confirmed = report.status === "confirmed";
      meta.appendChild(
        createChip(
          confirmed ? "✓ Confermato" : `Da confermare · ${report.uniqueReporterCount}/3`,
          confirmed ? "chip-confirmed" : "chip-pending"
        )
      );
    }
    if (report.reportCount != null) {
      meta.appendChild(createChip(`${report.reportCount} ${report.reportCount === 1 ? "segnalazione" : "segnalazioni"}`));
    }
    if (origin && report.location?.coordinates?.length >= 2) {
      meta.appendChild(createChip(formatDistance(distanceMeters(origin, report.location))));
    }
    const lastDate = report.lastReportedAt || report.createdAt;
    if (lastDate) {
      const time = document.createElement("time");
      time.className = "report-time";
      time.dateTime = lastDate;
      time.title = new Date(lastDate).toLocaleString("it-IT");
      time.textContent = formatRelativeTime(lastDate);
      meta.appendChild(time);
    }
    item.appendChild(meta);

    item.addEventListener("click", () => selectReportOnMap(report, item));
    item.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectReportOnMap(report, item);
      }
    });

    container.appendChild(item);
  }
}

async function loadReports({ silent = false } = {}) {
  if (isFetchingReports) {
    return;
  }

  isFetchingReports = true;
  if (!silent) {
    clearBoxStatus(reportsStatusBox);
    refreshReportsBtn.disabled = true;
    refreshReportsBtn.textContent = "Caricamento...";
  }

  try {
    // La mappa mostra gli Event aggregati: un marker per Event, non per Report
    const reports = await fetchEvents();
    lastFetchTimestamp = Date.now();
    lastFetchFailed = false;
    allReports = Array.isArray(reports) ? reports : [];
    clearBoxStatus(reportsStatusBox);
    updateReportsView();
  } catch (error) {
    // Mantiene i marker e i dati già caricati in caso di errore temporaneo del backend.
    lastFetchFailed = true;
    updateReportsView();
    const lastUpdate = new Date(lastFetchTimestamp).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
    showBoxStatus(
      reportsStatusBox,
      `${lastFetchTimestamp ? `Eventi fermi alle ${lastUpdate}` : "Eventi non caricati"}: ${error.message}`,
      "error"
    );
  } finally {
    isFetchingReports = false;
    if (!silent) {
      refreshReportsBtn.disabled = false;
      refreshReportsBtn.textContent = "Aggiorna";
    }
  }
}

function startPeriodicRefresh() {
  if (refreshTimerId !== null || document.hidden) {
    return;
  }
  refreshTimerId = setInterval(() => {
    if (!document.hidden) {
      loadReports({ silent: true });
    }
  }, REFRESH_INTERVAL_MS);
}

function stopPeriodicRefresh() {
  if (refreshTimerId !== null) {
    clearInterval(refreshTimerId);
    refreshTimerId = null;
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stopPeriodicRefresh();
    return;
  }

  if (Date.now() - lastFetchTimestamp >= REFRESH_INTERVAL_MS) {
    loadReports({ silent: true });
  }
  startPeriodicRefresh();
});

/* --- Tabs & Sidebar --- */
function switchTab(tabName) {
  if (!tabPanels[tabName]) return;
  activeTab = tabName;

  tabButtons.forEach((btn) => {
    const isTarget = btn.dataset.tab === tabName;
    btn.classList.toggle("is-active", isTarget);
    btn.setAttribute("aria-selected", String(isTarget));
  });

  Object.entries(tabPanels).forEach(([name, panel]) => {
    const isTarget = name === tabName;
    panel.classList.toggle("is-active", isTarget);
    panel.hidden = !isTarget;
  });

  if (tabName === "reports" && window.StreetSignalMap) {
    window.StreetSignalMap.setReports(getFilteredReports());
  }
}

tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* --- Pannelli dal basso: Eventi/Vicinanze (#sidebar) e Nuova segnalazione ---
   Uno solo aperto alla volta; la maniglia li riduce alla sola intestazione. */
function setSheetCollapsed(sheet, collapsed) {
  sheet.classList.toggle("is-collapsed", collapsed);
  sheet.querySelector(".sheet-handle").setAttribute("aria-expanded", String(!collapsed));
}

document.querySelectorAll(".bottom-sheet .sheet-handle").forEach((handle) => {
  const sheet = handle.closest(".bottom-sheet");
  handle.addEventListener("click", () => setSheetCollapsed(sheet, !sheet.classList.contains("is-collapsed")));
});

function isBrowseSheetOpen() {
  return !sidebar.hidden;
}

function openBrowseSheet() {
  if (isNewReportSheetOpen()) closeNewReportSheet({ restoreFocus: false });
  closeEventSheet();
  sidebar.hidden = false;
  setSheetCollapsed(sidebar, false);
  mobileSidebarOpenBtn.setAttribute("aria-expanded", "true");
}

function closeBrowseSheet() {
  sidebar.hidden = true;
  mobileSidebarOpenBtn.setAttribute("aria-expanded", "false");
}

mobileSidebarOpenBtn.addEventListener("click", () =>
  isBrowseSheetOpen() && !sidebar.classList.contains("is-collapsed") ? closeBrowseSheet() : openBrowseSheet()
);
sidebarToggleBtn.addEventListener("click", closeBrowseSheet);

function isNewReportSheetOpen() {
  return !newReportSheet.hidden;
}

function openNewReportSheet() {
  closeBrowseSheet();
  closeEventSheet();
  newReportSheet.hidden = false;
  setSheetCollapsed(newReportSheet, false);
  newReportOpenBtn.setAttribute("aria-expanded", "true");
  form.querySelector('input[name="eventType"]').focus();
}

function closeNewReportSheet({ restoreFocus = true } = {}) {
  newReportSheet.hidden = true;
  newReportOpenBtn.setAttribute("aria-expanded", "false");
  if (restoreFocus) newReportOpenBtn.focus();
}

newReportOpenBtn.addEventListener("click", () =>
  isNewReportSheetOpen() ? closeNewReportSheet() : openNewReportSheet()
);
sheetCloseBtn.addEventListener("click", () => closeNewReportSheet());
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!eventSheet.hidden) closeEventSheet();
  else if (isNewReportSheetOpen()) closeNewReportSheet();
  else if (isBrowseSheetOpen()) closeBrowseSheet();
});

/* --- Scheda di un evento (vetro) con le sue segnalazioni ed eliminazione --- */
const eventSheet = document.getElementById("event-sheet");
const eventSheetKicker = document.getElementById("event-sheet-kicker");
const eventSheetTitle = document.getElementById("event-sheet-title");
const eventSheetMeta = document.getElementById("event-sheet-meta");
const eventSheetProgress = document.getElementById("event-sheet-progress");
const eventSheetReports = document.getElementById("event-sheet-reports");
const eventSheetStatus = document.getElementById("event-sheet-status");
let openEvent = null;

function setEventSheetStatus(message, type = "info") {
  eventSheetStatus.textContent = message;
  eventSheetStatus.className = `status ${type}`;
  eventSheetStatus.hidden = !message;
}

function renderEventSummary(event) {
  eventSheetKicker.textContent = `Gravità ${(SEVERITY_LABELS[event.severity] || event.severity).toLowerCase()}`;
  eventSheetKicker.className = `event-kicker sev-${event.severity}`;
  eventSheetTitle.textContent = EVENT_TYPE_LABELS[event.eventType] || event.eventType;
  eventSheetMeta.innerHTML = "";
  const confirmed = event.status === "confirmed";
  eventSheetMeta.append(
    createChip(confirmed ? "✓ Confermato" : `Da confermare · ${event.uniqueReporterCount}/3`, confirmed ? "chip-confirmed" : "chip-pending"),
    createChip(`${event.reportCount} ${event.reportCount === 1 ? "segnalazione" : "segnalazioni"}`),
  );
  if (event.expiresAt) {
    const expiry = createChip(`Scade ${formatRelativeTime(event.expiresAt)}`);
    expiry.title = new Date(event.expiresAt).toLocaleString("it-IT");
    eventSheetMeta.appendChild(expiry);
  }
  // Tre tacche: quanti utenti distinti mancano alla conferma
  [...eventSheetProgress.children].forEach((dot, i) => dot.classList.toggle("is-on", i < event.uniqueReporterCount));
}

function renderEventReports(reports) {
  eventSheetReports.innerHTML = "";
  for (const report of reports) {
    const li = document.createElement("li");
    li.className = `event-report sev-${report.severity}`;

    const head = document.createElement("div");
    head.className = "event-report-head";
    const badge = document.createElement("span");
    badge.className = `badge badge-${report.severity}`;
    badge.textContent = SEVERITY_LABELS[report.severity] || report.severity;
    const time = document.createElement("time");
    time.className = "report-time";
    time.dateTime = report.createdAt;
    time.title = new Date(report.createdAt).toLocaleString("it-IT");
    time.textContent = formatRelativeTime(report.createdAt);
    head.append(badge, time);
    if (report.mine) head.appendChild(createChip("Tua", "chip-mine"));
    li.appendChild(head);

    const text = [report.road?.name, report.description].filter(Boolean).join(" · ");
    if (text) {
      const p = document.createElement("p");
      p.className = "event-report-text";
      p.textContent = text;
      li.appendChild(p);
    }
    if (report.mine) li.appendChild(createDeleteButton(report));
    eventSheetReports.appendChild(li);
  }
}

// Eliminazione in due tocchi: il primo chiede conferma, il secondo ritira la segnalazione
function createDeleteButton(report) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "danger-btn";
  btn.textContent = "Elimina";
  btn.addEventListener("click", async () => {
    if (!btn.classList.contains("is-confirming")) {
      btn.classList.add("is-confirming");
      btn.textContent = "Conferma eliminazione";
      setTimeout(() => {
        if (btn.isConnected && !btn.disabled) {
          btn.classList.remove("is-confirming");
          btn.textContent = "Elimina";
        }
      }, 4000);
      return;
    }
    btn.disabled = true;
    btn.textContent = "Eliminazione...";
    await deleteReport(report);
  });
  return btn;
}

async function deleteReport(report) {
  try {
    await withdrawReport(report.id);
  } catch (error) {
    setEventSheetStatus(`Eliminazione non riuscita: ${error.message}`, "error");
    if (openEvent) await openEventSheet(openEvent);
    return;
  }
  // Il backend ha già ricalcolato l'Event (conteggi, posizione, stato) o lo ha rimosso
  await loadReports({ silent: true });
  const updated = allReports.find((item) => item.id === report.eventId);
  if (updated && !eventSheet.hidden && openEvent && openEvent.id === updated.id) {
    await openEventSheet(updated);
    setEventSheetStatus("Segnalazione eliminata: evento aggiornato.", "success");
  } else if (!eventSheet.hidden) {
    renderEventReports([]);
    eventSheetMeta.innerHTML = "";
    setEventSheetStatus("Segnalazione eliminata: l'evento non aveva altre segnalazioni ed è stato rimosso.", "success");
  }
}

async function openEventSheet(event) {
  closeBrowseSheet();
  if (isNewReportSheetOpen()) closeNewReportSheet({ restoreFocus: false });
  openEvent = event;
  eventSheet.hidden = false;
  setEventSheetStatus("");
  renderEventSummary(event);
  eventSheetReports.innerHTML = '<li class="reports-empty">Caricamento...</li>';
  try {
    const reports = await fetchEventReports(event);
    if (openEvent !== event) return; // nel frattempo è stato aperto un altro evento
    renderEventReports(reports);
  } catch (error) {
    eventSheetReports.innerHTML = "";
    setEventSheetStatus(`Impossibile caricare le segnalazioni: ${error.message}`, "error");
  }
}

function closeEventSheet() {
  eventSheet.hidden = true;
  openEvent = null;
}

document.getElementById("event-sheet-close").addEventListener("click", closeEventSheet);
window.addEventListener("streetsignal:event-open", (e) => openEventSheet(e.detail));

/* --- Severity Filter Chips --- */
severityFilterChips.forEach((chip) => {
  chip.addEventListener("click", () => {
    activeSeverityFilter = chip.dataset.severityFilter || "all";
    severityFilterChips.forEach((el) => {
      el.classList.toggle("is-active", el === chip);
    });
    updateReportsView(true);
  });
});

/* --- Map Style Switcher & Quick Actions --- */
styleButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    const styleId = btn.dataset.style;
    styleButtons.forEach((el) => {
      const isSelected = el === btn;
      el.classList.toggle("is-active", isSelected);
      el.setAttribute("aria-pressed", String(isSelected));
    });
    if (window.StreetSignalMap) {
      window.StreetSignalMap.setStyle(styleId);
    }
  });
});

/* --- Modalità 3D & Controlli Fotocamera --- */
function sync3DControlsUI(enabled, pitch = 0) {
  if (toggle3DBtn) {
    toggle3DBtn.classList.toggle("is-active", enabled);
    toggle3DBtn.setAttribute("aria-pressed", String(enabled));
  }
  if (map3DControls) {
    map3DControls.hidden = !enabled;
  }
  if (mapPitchRange && mapPitchValue) {
    const rounded = Math.round(pitch);
    mapPitchRange.value = String(rounded);
    mapPitchValue.textContent = `${rounded}°`;
  }
}

function set3DModeEnabled(enabled) {
  if (!window.StreetSignalMap) return;
  const result = window.StreetSignalMap.set3DMode(enabled);
  if (!result.enabled && enabled) {
    sync3DControlsUI(false, 0);
    if (result.reason === "webgl_unsupported") {
      showBoxStatus(
        reportsStatusBox,
        "WebGL non supportato dal dispositivo: mantenuta la modalità 2D.",
        "error"
      );
    }
    return;
  }
  sync3DControlsUI(result.enabled, result.pitch || 0);
}

if (toggle3DBtn) {
  toggle3DBtn.addEventListener("click", () => {
    const currentlyActive = window.StreetSignalMap?.is3DActive?.() || false;
    set3DModeEnabled(!currentlyActive);
  });
}

if (mapPitchRange) {
  mapPitchRange.addEventListener("input", () => {
    const pitch = Number(mapPitchRange.value);
    if (mapPitchValue) {
      mapPitchValue.textContent = `${pitch}°`;
    }
    if (window.StreetSignalMap) {
      window.StreetSignalMap.setPitch(pitch);
    }
  });
}

if (mapRotateLeftBtn) {
  mapRotateLeftBtn.addEventListener("click", () => {
    if (window.StreetSignalMap) {
      window.StreetSignalMap.rotateBy(-30);
    }
  });
}

if (mapRotateRightBtn) {
  mapRotateRightBtn.addEventListener("click", () => {
    if (window.StreetSignalMap) {
      window.StreetSignalMap.rotateBy(30);
    }
  });
}

if (mapReset2DBtn) {
  mapReset2DBtn.addEventListener("click", () => {
    set3DModeEnabled(false);
  });
}

/* --- Azioni rapide mappa & Barra superiore --- */
if (mapLocateBtn) {
  mapLocateBtn.addEventListener("click", async () => {
    mapLocateBtn.disabled = true;
    try {
      await window.StreetSignalLocation.obtainCurrentPosition({ centerMap: true, zoom: 16 });
    } finally {
      mapLocateBtn.disabled = false;
    }
  });
}

if (mapSearchLocateBtn) {
  mapSearchLocateBtn.addEventListener("click", async () => {
    mapSearchLocateBtn.disabled = true;
    try {
      const pos = await window.StreetSignalLocation.obtainCurrentPosition({ centerMap: true, zoom: 16 });
      const road = await window.StreetSignalLocation.reverseGeocodeRoad(pos.latitude, pos.longitude);
      if (road && mapSearchInput) {
        mapSearchInput.value = road;
        if (mapSearchClearBtn) mapSearchClearBtn.hidden = false;
      }
    } finally {
      mapSearchLocateBtn.disabled = false;
    }
  });
}

if (mapFitBtn) {
  mapFitBtn.addEventListener("click", () => {
    if (window.StreetSignalMap) {
      window.StreetSignalMap.fitToReports();
    }
  });
}

/* --- Barra di ricerca superiore stile Google Maps --- */
window.StreetSignalAutocomplete.attach({
  input: mapSearchInput,
  dropdown: mapSearchDropdown,
  clearBtn: mapSearchClearBtn,
  onGetLocation: async () => {
    const pos = await window.StreetSignalLocation.obtainCurrentPosition({ centerMap: true, zoom: 16 });
    const road = await window.StreetSignalLocation.reverseGeocodeRoad(pos.latitude, pos.longitude);
    if (road && mapSearchInput) {
      mapSearchInput.value = road;
      if (mapSearchClearBtn) mapSearchClearBtn.hidden = false;
    }
  },
  onSelectPlace: (place) => {
    if (mapSearchInput) {
      mapSearchInput.value = place.label;
      if (mapSearchClearBtn) mapSearchClearBtn.hidden = false;
    }
    if (window.StreetSignalMap) {
      window.StreetSignalMap.centerOn(place.longitude, place.latitude, 16);
    }
    if (isNewReportSheetOpen()) {
      latitudeInput.value = place.latitude.toFixed(6);
      longitudeInput.value = place.longitude.toFixed(6);
      roadNameInput.value = place.streetName || place.label;
      if (roadNameClearBtn) roadNameClearBtn.hidden = false;
    } else if (activeTab === "nearby") {
      nearbyLatInput.value = place.latitude.toFixed(6);
      nearbyLonInput.value = place.longitude.toFixed(6);
    }
  },
});

/* --- Completamento strada nel form Nuova Segnalazione --- */
async function fillFormWithCurrentLocation() {
  clearStatus();
  geoBtn.disabled = true;
  geoBtn.textContent = "Rilevamento...";

  try {
    const pos = await window.StreetSignalLocation.obtainCurrentPosition({ centerMap: true, zoom: 16 });
    latitudeInput.value = pos.latitude.toFixed(6);
    longitudeInput.value = pos.longitude.toFixed(6);

    const detectedRoad = await window.StreetSignalLocation.reverseGeocodeRoad(pos.latitude, pos.longitude);
    if (detectedRoad) {
      roadNameInput.value = detectedRoad;
      if (roadNameClearBtn) roadNameClearBtn.hidden = false;
    }

    if (pos.source === "fallback") {
      showStatus("Geolocalizzazione precisa non disponibile: usato il centro mappa attuale.", "success");
    }
  } finally {
    geoBtn.disabled = false;
    geoBtn.textContent = "Usa la mia posizione";
  }
}

window.StreetSignalAutocomplete.attach({
  input: roadNameInput,
  dropdown: roadNameDropdown,
  clearBtn: roadNameClearBtn,
  onGetLocation: fillFormWithCurrentLocation,
  onSelectPlace: (place) => {
    roadNameInput.value = place.streetName || place.label;
    if (roadNameClearBtn) roadNameClearBtn.hidden = false;
    latitudeInput.value = place.latitude.toFixed(6);
    longitudeInput.value = place.longitude.toFixed(6);
    if (window.StreetSignalMap) {
      window.StreetSignalMap.centerOn(place.longitude, place.latitude, 16);
    }
  },
});

/* --- Form Nuova Segnalazione --- */
geoBtn.addEventListener("click", fillFormWithCurrentLocation);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearStatus();

  if (!form.reportValidity()) {
    return;
  }

  const latitude = Number.parseFloat(latitudeInput.value);
  const longitude = Number.parseFloat(longitudeInput.value);
  const description = descriptionInput.value.trim();
  // maxlength non vale per i nomi inseriti dal completamento, quindi si taglia anche qui
  const roadName = roadNameInput.value.trim().slice(0, roadNameInput.maxLength);

  const payload = {
    eventType: form.elements.eventType.value,
    severity: form.elements.severity.value,
    description: description.length > 0 ? description : null,
    road: roadName.length > 0 ? { name: roadName } : null,
    location: {
      type: "Point",
      coordinates: [longitude, latitude],
    },
  };

  submitBtn.disabled = true;
  submitBtn.textContent = "Invio in corso...";

  try {
    let data = await submitReport(payload);
    form.reset();

    if (!data.eventId) {
      submitBtn.textContent = "In elaborazione...";
      showStatus("Segnalazione ricevuta, in elaborazione...", "success");
      data = await waitForReport(data.reportId);
      if (!data) {
        showStatus("Segnalazione ricevuta: comparirà sulla mappa appena sarà elaborata.", "success");
        return;
      }
      clearStatus();
    }

    // La segnalazione può essere confluita in un Event esistente: ricarica gli Event,
    // porta la mappa su quello a cui è stata associata e ne apre la scheda (da lì si può eliminare)
    await loadReports({ silent: true });
    const targetEvent = allReports.find((item) => item.id === data.eventId);
    if (targetEvent && window.StreetSignalMap) {
      window.StreetSignalMap.focusReport(targetEvent);
      setEventSheetStatus(
        targetEvent.reportCount > 1
          ? `Segnalazione inviata e aggiunta a un evento già segnalato (${targetEvent.uniqueReporterCount} utenti).`
          : "Segnalazione inviata: è nato un nuovo evento. Servono 3 utenti diversi per confermarlo.",
        "success"
      );
    } else {
      showStatus("Segnalazione inviata.", "success");
    }
  } catch (error) {
    showStatus(`Errore durante l'invio: ${error.message}`, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Invia segnalazione";
  }
});

/* --- Ricerca nelle vicinanze --- */
nearbyGeoBtn.addEventListener("click", async () => {
  clearBoxStatus(nearbyStatusBox);
  nearbyGeoBtn.disabled = true;

  try {
    const pos = await window.StreetSignalLocation.obtainCurrentPosition({ centerMap: true, zoom: 14 });
    nearbyLatInput.value = pos.latitude.toFixed(6);
    nearbyLonInput.value = pos.longitude.toFixed(6);
    nearbyForm.requestSubmit();
  } finally {
    nearbyGeoBtn.disabled = false;
  }
});

if (nearbyMapCenterBtn) {
  nearbyMapCenterBtn.addEventListener("click", () => {
    clearBoxStatus(nearbyStatusBox);
    const center = window.StreetSignalMap ? window.StreetSignalMap.getCenter() : null;
    if (!center) {
      showBoxStatus(nearbyStatusBox, "Mappa non ancora pronta per leggere il centro.", "error");
      return;
    }
    nearbyLatInput.value = center.latitude.toFixed(6);
    nearbyLonInput.value = center.longitude.toFixed(6);
    nearbyForm.requestSubmit();
  });
}

const radiusChips = document.querySelectorAll(".radius-picker [data-radius]");
function syncRadiusChips() {
  radiusChips.forEach((chip) => {
    const active = chip.dataset.radius === nearbyRadiusInput.value;
    chip.classList.toggle("is-active", active);
    chip.setAttribute("aria-pressed", String(active));
  });
}
radiusChips.forEach((chip) => {
  chip.addEventListener("click", () => {
    nearbyRadiusInput.value = chip.dataset.radius;
    syncRadiusChips();
    // Con un punto già scelto, cambiare raggio rilancia la ricerca
    if (nearbyLatInput.value && nearbyLonInput.value) nearbyForm.requestSubmit();
  });
});
nearbyRadiusInput.addEventListener("input", syncRadiusChips);
syncRadiusChips();

nearbyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearBoxStatus(nearbyStatusBox);

  if (!nearbyForm.checkValidity()) {
    document.getElementById("nearby-manual").open = true;
    nearbyForm.reportValidity();
    return;
  }

  const latitude = Number.parseFloat(nearbyLatInput.value);
  const longitude = Number.parseFloat(nearbyLonInput.value);
  const radius = Number.parseFloat(nearbyRadiusInput.value);

  nearbySubmitBtn.disabled = true;
  nearbySubmitBtn.textContent = "Ricerca...";

  try {
    const reports = await fetchNearbyEvents(latitude, longitude, radius);
    renderReportList(
      nearbyList,
      reports,
      `Nessun evento entro ${formatDistance(radius)}.`,
      true,
      { latitude, longitude }
    );
    showBoxStatus(
      nearbyStatusBox,
      `${reports.length} ${reports.length === 1 ? "evento" : "eventi"} entro ${formatDistance(radius)}, dal più vicino.`,
      "success"
    );
    if (window.StreetSignalMap) {
      window.StreetSignalMap.setReports(reports);
      window.StreetSignalMap.centerOn(longitude, latitude, 14);
    }
  } catch (error) {
    showBoxStatus(nearbyStatusBox, `Errore durante la ricerca: ${error.message}`, "error");
  } finally {
    nearbySubmitBtn.disabled = false;
    nearbySubmitBtn.textContent = "Cerca nelle vicinanze";
  }
});

refreshReportsBtn.addEventListener("click", () => loadReports({ silent: false }));

/* --- Inizializzazione --- */
(async () => {
  if (window.StreetSignalMap) {
    await window.StreetSignalMap.init({
      onMapClick: ({ latitude, longitude }) => {
        if (isNewReportSheetOpen()) {
          latitudeInput.value = latitude.toFixed(6);
          longitudeInput.value = longitude.toFixed(6);
        } else if (activeTab === "nearby") {
          nearbyLatInput.value = latitude.toFixed(6);
          nearbyLonInput.value = longitude.toFixed(6);
        }
      },
      onCameraChange: ({ pitch, is3DEnabled }) => {
        if (is3DEnabled && mapPitchRange && mapPitchValue) {
          mapPitchRange.value = String(pitch);
          mapPitchValue.textContent = `${pitch}°`;
        }
      },
    });
    const is3D = window.StreetSignalMap.is3DActive();
    sync3DControlsUI(is3D, is3D ? 52 : 0);
  }

  await loadReports({ silent: false });
  startPeriodicRefresh();

  // Se il permesso di geolocalizzazione è già concesso, mostra subito il puntino blu sulla mappa.
  if (navigator.permissions && typeof navigator.permissions.query === "function") {
    try {
      const perm = await navigator.permissions.query({ name: "geolocation" });
      if (perm.state === "granted") {
        window.StreetSignalLocation.obtainCurrentPosition({ centerMap: false });
      }
    } catch {
      // Ignora se Permissions API non supporta geolocation.
    }
  }
})();
