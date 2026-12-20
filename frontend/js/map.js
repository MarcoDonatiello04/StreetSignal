(() => {
  const DEFAULT_CENTER = [14.2681, 40.8518]; // Napoli [lon, lat]
  const DEFAULT_ZOOM = 12;
  const DEFAULT_3D_PITCH = 52;
  const DEFAULT_3D_BEARING = -18;
  const MIN_3D_BUILDING_ZOOM = 15;
  const MIN_EXTRUSION_RENDER_ZOOM = 14;
  const BUILDINGS_SOURCE_ID = "osm-buildings-source";
  const BUILDINGS_LAYER_ID = "osm-buildings-extrusion";
  const BUILDINGS_TILEJSON_URL = "https://tiles.openfreemap.org/planet/latest";
  const ALLOWED_STYLES = new Set(["road", "satellite", "grayscale_dark"]);

  const BUILDING_PALETTES = {
    road: {
      low: "#e2e8f0",
      mid: "#cbd5e1",
      high: "#94a3b8",
      opacity: 0.85,
    },
    grayscale_dark: {
      low: "#1e293b",
      mid: "#334155",
      high: "#475569",
      opacity: 0.88,
    },
    satellite: {
      low: "#e2e8f0",
      mid: "#cbd5e1",
      high: "#94a3b8",
      opacity: 0.65,
    },
  };

  const SEVERITY_META = {
    high: { color: "#dc2626", label: "Alta", badgeClass: "badge-high" },
    medium: { color: "#f97316", label: "Media", badgeClass: "badge-medium" },
    low: { color: "#16a34a", label: "Bassa", badgeClass: "badge-low" },
  };

  const EVENT_STATUS_LABELS = {
    pending: "Da confermare",
    confirmed: "Confermato",
  };

  const EVENT_LABELS = {
    accident: "Incidente",
    traffic_jam: "Coda / Traffico bloccato",
    slow_traffic: "Rallentamento",
    free_flow: "Traffico scorrevole",
    roadworks: "Lavori in corso",
    road_closed: "Strada chiusa",
    vehicle_stopped: "Veicolo fermo",
    weather: "Meteo avverso",
  };

  let mapInstance = null;
  let reportsDataSource = null;
  let reportsBubbleLayer = null;
  let buildingsExtrusionLayer = null;
  let popupInstance = null;
  let userLocationMarker = null;
  let pendingUserLocation = null;
  let lastUserLocation = null;
  let isMapReady = false;
  let initPromise = null;
  let deferredInitScheduled = false;
  let currentStyle = "road";
  let is3DEnabled = false;
  let pendingReports = null;
  let lastReportsSignature = null;
  let activeReportsById = new Map();
  let markerClickGuard = false;
  let onMapClickCallback = null;
  let onCameraChangeCallback = null;

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isLocalHost() {
    const host = window.location.hostname;
    return host === "localhost" || host === "127.0.0.1" || host === "";
  }

  function loadLocalConfigIfNeeded() {
    if (window.STREETSIGNAL_CONFIG || !isLocalHost()) {
      return Promise.resolve();
    }

    return new Promise((resolve) => {
      const script = document.createElement("script");
      script.src = "js/config.local.js";
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => resolve();
      document.head.appendChild(script);
    });
  }

  let mapsAuth = null; // { accessToken, expiresOn (secondi epoch), clientId }
  let mapsAuthPromise = null;

  async function fetchMapsAuth() {
    const res = await fetch(`${window.API_BASE_URL || "/api"}/maps/token`, { cache: "no-store" });
    if (!res.ok) {
      throw new Error(`Token Azure Maps non disponibile (HTTP ${res.status})`);
    }
    return res.json();
  }

  // Token Entra ID emesso dal backend, riusato finché mancano più di 5 minuti alla scadenza.
  function getMapsAuth() {
    if (mapsAuth && mapsAuth.expiresOn * 1000 - Date.now() > 5 * 60 * 1000) {
      return Promise.resolve(mapsAuth);
    }
    if (!mapsAuthPromise) {
      mapsAuthPromise = fetchMapsAuth()
        .then((auth) => {
          mapsAuth = auth;
          return auth;
        })
        .finally(() => {
          mapsAuthPromise = null;
        });
    }
    return mapsAuthPromise;
  }

  // Header per le chiamate REST dirette ad Azure Maps (ricerca, reverse geocoding).
  async function getAuthHeaders() {
    const auth = await getMapsAuth();
    return { Authorization: `Bearer ${auth.accessToken}`, "x-ms-client-id": auth.clientId };
  }

  function showConfigBanner(message) {
    const banner = document.getElementById("map-config-banner");
    const msgEl = document.getElementById("map-config-message");
    if (!banner || !msgEl) return;
    if (message) {
      msgEl.innerHTML = message;
    }
    banner.hidden = false;
  }

  function hideConfigBanner() {
    const banner = document.getElementById("map-config-banner");
    if (banner) {
      banner.hidden = true;
    }
  }

  function parseCoordinates(report) {
    const loc = report?.location;
    if (!loc || loc.type !== "Point" || !Array.isArray(loc.coordinates) || loc.coordinates.length < 2) {
      return null;
    }
    const lon = Number(loc.coordinates[0]);
    const lat = Number(loc.coordinates[1]);
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
      return null;
    }
    if (lon < -180 || lon > 180 || lat < -90 || lat > 90) {
      return null;
    }
    return [lon, lat];
  }

  function getSeverityMeta(severity) {
    return SEVERITY_META[severity] || SEVERITY_META.low;
  }

  function sanitizePhotoUrl(url) {
    if (typeof url !== "string" || !url.trim()) return null;
    try {
      const parsed = new URL(url.trim());
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch {
      return null;
    }
    return null;
  }

  function buildPopupHtml(report) {
    const sev = getSeverityMeta(report.severity);
    const eventTitle = EVENT_LABELS[report.eventType] || report.eventType || "Segnalazione";
    const roadName = report.road && report.road.name ? report.road.name : null;
    const description = report.description ? report.description : null;
    // Un Event mostra la data dell'ultima segnalazione, un Report la propria
    const lastDate = report.lastReportedAt || report.createdAt;
    const createdAt = lastDate ? new Date(lastDate).toLocaleString("it-IT") : null;
    const photoUrl = sanitizePhotoUrl(report.photoUrl);

    const parts = [
      `<div class="ss-popup">`,
      `<div class="ss-popup-header">`,
      `<h3 class="ss-popup-title">${escapeHtml(eventTitle)}</h3>`,
      `<span class="badge ${sev.badgeClass}">${escapeHtml(sev.label)}</span>`,
      `</div>`,
    ];

    if (roadName) {
      parts.push(`<p class="ss-popup-road">${escapeHtml(roadName)}</p>`);
    }

    if (description) {
      parts.push(`<p class="ss-popup-desc">${escapeHtml(description)}</p>`);
    }

    const metaRows = [];
    if (createdAt) {
      metaRows.push(`<span><strong>Data:</strong> ${escapeHtml(createdAt)}</span>`);
    }
    if (report.reportCount != null) {
      metaRows.push(`<span><strong>Segnalazioni:</strong> ${escapeHtml(report.reportCount)} · <strong>Utenti:</strong> ${escapeHtml(report.uniqueReporterCount)}</span>`);
    }
    if (report.status) {
      metaRows.push(`<span><strong>Stato:</strong> ${escapeHtml(EVENT_STATUS_LABELS[report.status] || report.status)}</span>`);
    }

    if (metaRows.length > 0) {
      parts.push(`<div class="ss-popup-meta">${metaRows.join("")}</div>`);
    }

    if (photoUrl) {
      parts.push(
        `<img class="ss-popup-photo" src="${escapeHtml(photoUrl)}" alt="Foto della segnalazione" loading="lazy">`
      );
    }

    parts.push(`</div>`);
    return parts.join("");
  }

  function openReportPopup(report, position) {
    if (!mapInstance || !popupInstance || !isMapReady || !report) return;
    popupInstance.setOptions({
      content: buildPopupHtml(report),
      position,
    });
    popupInstance.open(mapInstance);
  }

  function reportToFeature(report, index = 0) {
    const coords = parseCoordinates(report);
    if (!coords) return null;

    const featureId = report.id ? String(report.id) : `report-${index}-${coords[0]}-${coords[1]}`;
    return {
      featureId,
      coords,
      feature: new atlas.data.Feature(
        new atlas.data.Point(coords),
        {
          reportId: featureId,
          severity: report.severity || "low",
          eventType: report.eventType || "",
        },
        featureId
      ),
    };
  }

  function computeReportsSignature(reports) {
    if (!Array.isArray(reports) || reports.length === 0) {
      return "empty";
    }
    return reports
      .map((r) => {
        const coords = Array.isArray(r?.location?.coordinates) ? r.location.coordinates.join(",") : "";
        return `${r?.id || ""}|${r?.severity || ""}|${r?.eventId || ""}|${r?.createdAt || ""}|${coords}`;
      })
      .sort()
      .join(";");
  }

  function applyReportsToDataSource(reports) {
    if (!mapInstance || !reportsDataSource || !isMapReady) {
      pendingReports = reports;
      return;
    }

    const safeReports = Array.isArray(reports) ? reports : [];
    const nextSignature = computeReportsSignature(safeReports);
    if (nextSignature === lastReportsSignature) {
      return;
    }

    const features = [];
    const nextMap = new Map();

    safeReports.forEach((report, idx) => {
      const built = reportToFeature(report, idx);
      if (!built) return;
      features.push(built.feature);
      nextMap.set(built.featureId, { report, coords: built.coords });
    });

    activeReportsById = nextMap;
    lastReportsSignature = nextSignature;

    // Aggiorna la DataSource in un'unica operazione batch senza ricreare mappa o layer.
    reportsDataSource.setShapes(features);

    if (popupInstance && popupInstance.isOpen()) {
      popupInstance.close();
    }
  }

  function addReport(report) {
    if (!report) return false;
    const built = reportToFeature(report);
    if (!built) return false;

    if (!mapInstance || !reportsDataSource || !isMapReady) {
      const current = Array.isArray(pendingReports) ? pendingReports : [];
      pendingReports = [report, ...current.filter((item) => item.id !== report.id)];
      return true;
    }

    if (activeReportsById.has(built.featureId)) {
      reportsDataSource.remove(built.featureId);
    }
    reportsDataSource.add(built.feature);
    activeReportsById.set(built.featureId, { report, coords: built.coords });
    lastReportsSignature = null;
    return true;
  }

  function removeReport(reportId) {
    if (!reportId || !reportsDataSource || !isMapReady) return false;
    const key = String(reportId);
    if (!activeReportsById.has(key)) return false;
    reportsDataSource.remove(key);
    activeReportsById.delete(key);
    lastReportsSignature = null;
    return true;
  }

  function getBuildingPalette(styleId) {
    return BUILDING_PALETTES[styleId] || BUILDING_PALETTES.road;
  }

  function buildExtrusionFillColor(styleId) {
    const palette = getBuildingPalette(styleId);
    return [
      "interpolate",
      ["linear"],
      ["coalesce", ["get", "render_height"], 5],
      0,
      palette.low,
      25,
      palette.mid,
      60,
      palette.high,
    ];
  }

  function createBuildingsLayer(visible) {
    if (!mapInstance || !isMapReady) return;
    try {
      const buildingsSource = new atlas.source.VectorTileSource(BUILDINGS_SOURCE_ID, {
        url: BUILDINGS_TILEJSON_URL,
        minZoom: 13,
        maxZoom: 14,
      });
      mapInstance.sources.add(buildingsSource);

      const palette = getBuildingPalette(currentStyle);
      buildingsExtrusionLayer = new atlas.layer.PolygonExtrusionLayer(
        BUILDINGS_SOURCE_ID,
        BUILDINGS_LAYER_ID,
        {
          sourceLayer: "building",
          filter: ["!=", ["get", "hide_3d"], true],
          height: ["max", 0, ["coalesce", ["get", "render_height"], 5]],
          base: ["max", 0, ["coalesce", ["get", "render_min_height"], 0]],
          fillColor: buildExtrusionFillColor(currentStyle),
          fillOpacity: palette.opacity,
          verticalGradient: true,
          minZoom: MIN_EXTRUSION_RENDER_ZOOM,
          visible: Boolean(visible),
        }
      );

      mapInstance.layers.add(buildingsExtrusionLayer, "reports-bubble-layer");
    } catch {
      buildingsExtrusionLayer = null;
    }
  }

  function syncBuildingsLayer({ visible, styleId } = {}) {
    if (!buildingsExtrusionLayer) return;
    const options = {};
    if (typeof visible === "boolean") {
      options.visible = visible;
    }
    if (styleId) {
      const palette = getBuildingPalette(styleId);
      options.fillColor = buildExtrusionFillColor(styleId);
      options.fillOpacity = palette.opacity;
    }
    if (Object.keys(options).length > 0) {
      buildingsExtrusionLayer.setOptions(options);
    }
  }

  function isElementVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && !document.hidden;
  }

  function waitForMapVisibility(containerEl) {
    if (isElementVisible(containerEl)) {
      return Promise.resolve();
    }

    return new Promise((resolve) => {
      let resolved = false;
      const done = () => {
        if (resolved) return;
        if (!isElementVisible(containerEl)) return;
        resolved = true;
        observer.disconnect();
        document.removeEventListener("visibilitychange", done);
        resolve();
      };

      const observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            done();
          }
        },
        { threshold: 0.01 }
      );
      observer.observe(containerEl);
      document.addEventListener("visibilitychange", done);
    });
  }

  async function initializeMap() {
    if (initPromise) {
      return initPromise;
    }

    initPromise = (async () => {
      const mapContainer = document.getElementById("azure-map");
      if (!mapContainer) return null;

      await loadLocalConfigIfNeeded();
      await waitForMapVisibility(mapContainer);

      if (typeof atlas === "undefined") {
        showConfigBanner(
          "Impossibile caricare Azure Maps Web SDK. Verifica la connessione di rete e ricarica la pagina."
        );
        return null;
      }

      let auth;
      try {
        auth = await getMapsAuth();
      } catch {
        showConfigBanner(
          "Impossibile ottenere il token Azure Maps dal backend. Verifica che il backend sia avviato e che le variabili <code>MAPS_*</code> siano configurate."
        );
        return null;
      }

      hideConfigBanner();

      // Inizializzazione singola su centro di Napoli in modalità 3D predefinita (con fallback 2D se WebGL non è supportato).
      // Sul telefono si parte in 2D: più leggibile e meno pesante per batteria e GPU
      const initial3D = isWebGLSupported() && !window.matchMedia("(max-width: 860px)").matches;
      is3DEnabled = initial3D;

      mapInstance = new atlas.Map("azure-map", {
        center: DEFAULT_CENTER,
        zoom: initial3D ? Math.max(DEFAULT_ZOOM, MIN_3D_BUILDING_ZOOM) : DEFAULT_ZOOM,
        pitch: initial3D ? DEFAULT_3D_PITCH : 0,
        bearing: initial3D ? DEFAULT_3D_BEARING : 0,
        style: currentStyle,
        showBuildingModels: false,
        language: "it-IT",
        authOptions: {
          // Token Entra ID dal backend: l'SDK richiama getToken quando il token sta per scadere.
          authType: "anonymous",
          clientId: auth.clientId,
          getToken: (resolve, reject) => {
            getMapsAuth()
              .then((current) => resolve(current.accessToken))
              .catch(reject);
          },
        },
      });

      mapInstance.controls.add(
        [
          new atlas.control.ZoomControl(),
          new atlas.control.CompassControl(),
          new atlas.control.PitchControl(),
        ],
        { position: "bottom-right" }
      );

      popupInstance = new atlas.Popup({
        pixelOffset: [0, -14],
        closeButton: true,
      });

      if (typeof ResizeObserver !== "undefined") {
        let resizeRaf = null;
        const resizeObserver = new ResizeObserver(() => {
          if (!mapInstance || !isMapReady) return;
          if (resizeRaf) cancelAnimationFrame(resizeRaf);
          resizeRaf = requestAnimationFrame(() => mapInstance.resize());
        });
        resizeObserver.observe(mapContainer);
      }

      await new Promise((resolve) => {
        mapInstance.events.add("ready", () => {
          isMapReady = true;

          // Creazione singola di DataSource e BubbleLayer persistenti.
          reportsDataSource = new atlas.source.DataSource("reports-source");
          mapInstance.sources.add(reportsDataSource);

          reportsBubbleLayer = new atlas.layer.BubbleLayer(reportsDataSource, "reports-bubble-layer", {
            color: [
              "match",
              ["get", "severity"],
              "high",
              "#dc2626",
              "medium",
              "#f97316",
              "low",
              "#16a34a",
              "#16a34a",
            ],
            radius: 9,
            strokeColor: "#ffffff",
            strokeWidth: 2.5,
            opacity: 0.95,
          });
          mapInstance.layers.add(reportsBubbleLayer);
          createBuildingsLayer(is3DEnabled);

          mapInstance.events.add("mouseenter", reportsBubbleLayer, () => {
            mapInstance.getCanvasContainer().style.cursor = "pointer";
          });

          mapInstance.events.add("mouseleave", reportsBubbleLayer, () => {
            mapInstance.getCanvasContainer().style.cursor = "";
          });

          mapInstance.events.add("click", reportsBubbleLayer, (event) => {
            if (!event.shapes || event.shapes.length === 0) return;
            markerClickGuard = true;
            setTimeout(() => {
              markerClickGuard = false;
            }, 50);

            const shape = event.shapes[0];
            const props = shape.getProperties ? shape.getProperties() : shape.properties;
            const entry = props?.reportId ? activeReportsById.get(String(props.reportId)) : null;
            if (entry) {
              openReportPopup(entry.report, entry.coords);
            }
          });

          mapInstance.events.add("click", (event) => {
            if (markerClickGuard || !event.position || !onMapClickCallback) {
              return;
            }
            const [longitude, latitude] = event.position;
            onMapClickCallback({ latitude, longitude });
          });

          mapInstance.events.add("pitchend", () => {
            if (onCameraChangeCallback && mapInstance) {
              const cam = mapInstance.getCamera();
              onCameraChangeCallback({
                pitch: Math.round(cam.pitch || 0),
                bearing: Math.round(cam.bearing || 0),
                is3DEnabled,
              });
            }
          });

          if (pendingReports !== null) {
            const queued = pendingReports;
            pendingReports = null;
            applyReportsToDataSource(queued);
          }

          if (pendingUserLocation !== null) {
            const [lon, lat] = pendingUserLocation;
            pendingUserLocation = null;
            applyUserLocationMarker(lon, lat);
          }

          mapInstance.resize();
          resolve();
        });
      });

      return mapInstance;
    })();

    return initPromise;
  }

  function init(options = {}) {
    if (typeof options.onMapClick === "function") {
      onMapClickCallback = options.onMapClick;
    }
    if (typeof options.onCameraChange === "function") {
      onCameraChangeCallback = options.onCameraChange;
    }

    if (initPromise) {
      return initPromise;
    }

    if (!deferredInitScheduled) {
      deferredInitScheduled = true;
    }

    return initializeMap();
  }

  function setStyle(styleId) {
    if (!ALLOWED_STYLES.has(styleId) || currentStyle === styleId) return;
    currentStyle = styleId;
    if (mapInstance && isMapReady) {
      mapInstance.setStyle({
        style: styleId,
        showBuildingModels: buildingsExtrusionLayer ? false : is3DEnabled,
      });
      syncBuildingsLayer({ styleId });
    }
  }

  function isWebGLSupported() {
    try {
      const canvas = document.createElement("canvas");
      return !!(
        window.WebGLRenderingContext &&
        (canvas.getContext("webgl2") || canvas.getContext("webgl"))
      );
    } catch {
      return false;
    }
  }

  function set3DMode(enabled) {
    if (!mapInstance || !isMapReady) {
      return { enabled: false, reason: "not_ready" };
    }

    if (enabled) {
      if (!isWebGLSupported()) {
        is3DEnabled = false;
        return { enabled: false, reason: "webgl_unsupported" };
      }

      try {
        is3DEnabled = true;
        mapInstance.setStyle({
          showBuildingModels: buildingsExtrusionLayer ? false : true,
        });
        syncBuildingsLayer({ visible: true });

        const cam = mapInstance.getCamera();
        const nextBearing =
          typeof cam.bearing === "number" && Math.abs(cam.bearing) > 1
            ? cam.bearing
            : DEFAULT_3D_BEARING;
        const nextZoom = Math.max(cam.zoom || DEFAULT_ZOOM, MIN_3D_BUILDING_ZOOM);

        mapInstance.setCamera({
          pitch: DEFAULT_3D_PITCH,
          bearing: nextBearing,
          zoom: nextZoom,
          type: "ease",
          duration: 500,
        });

        return {
          enabled: true,
          pitch: DEFAULT_3D_PITCH,
          bearing: Math.round(nextBearing),
        };
      } catch {
        is3DEnabled = false;
        try {
          mapInstance.setStyle({ showBuildingModels: false });
          syncBuildingsLayer({ visible: false });
          mapInstance.setCamera({ pitch: 0, bearing: 0 });
        } catch {
          // Ignora errori di ripristino.
        }
        return { enabled: false, reason: "render_error" };
      }
    }

    is3DEnabled = false;
    try {
      mapInstance.setStyle({ showBuildingModels: false });
    } catch {
      // Ignora se lo stile non supporta showBuildingModels.
    }
    syncBuildingsLayer({ visible: false });
    mapInstance.setCamera({
      pitch: 0,
      bearing: 0,
      type: "ease",
      duration: 450,
    });
    return { enabled: false, pitch: 0, bearing: 0 };
  }

  function setPitch(pitchDegrees) {
    if (!mapInstance || !isMapReady) return;
    const clamped = Math.max(0, Math.min(65, Number(pitchDegrees) || 0));
    mapInstance.setCamera({ pitch: clamped });
  }

  function rotateBy(deltaDegrees) {
    if (!mapInstance || !isMapReady) return;
    const cam = mapInstance.getCamera();
    const nextBearing = (cam.bearing || 0) + (Number(deltaDegrees) || 0);
    mapInstance.setCamera({
      bearing: nextBearing,
      type: "ease",
      duration: 300,
    });
  }

  function setReports(reports) {
    applyReportsToDataSource(Array.isArray(reports) ? reports : []);
  }

  function focusReport(report) {
    if (!mapInstance || !isMapReady || !report) return false;
    const coords = parseCoordinates(report);
    if (!coords) return false;

    const currentZoom = mapInstance.getCamera().zoom || DEFAULT_ZOOM;
    mapInstance.setCamera({
      center: coords,
      zoom: Math.max(currentZoom, 15),
      type: "ease",
      duration: 450,
    });
    openReportPopup(report, coords);
    return true;
  }

  function fitToReports() {
    if (!mapInstance || !isMapReady) return false;
    const positions = Array.from(activeReportsById.values()).map((entry) => entry.coords);

    if (positions.length === 0) return false;
    if (positions.length === 1) {
      centerOn(positions[0][0], positions[0][1], 14);
      return true;
    }

    const bounds = atlas.data.BoundingBox.fromPositions(positions);
    mapInstance.setCamera({
      bounds,
      padding: 70,
      type: "ease",
      duration: 450,
    });
    return true;
  }

  function centerOn(longitude, latitude, zoom = 14) {
    if (!mapInstance || !isMapReady) return;
    if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return;
    mapInstance.setCamera({
      center: [longitude, latitude],
      zoom,
      type: "ease",
      duration: 450,
    });
  }

  function getCenter() {
    if (!mapInstance || !isMapReady) return null;
    const center = mapInstance.getCamera().center;
    if (!Array.isArray(center) || center.length < 2) return null;
    return { longitude: center[0], latitude: center[1] };
  }

  function applyUserLocationMarker(longitude, latitude) {
    if (!mapInstance || !isMapReady) {
      pendingUserLocation = [longitude, latitude];
      return;
    }

    const position = [longitude, latitude];
    lastUserLocation = { longitude, latitude };

    if (!userLocationMarker) {
      const el = document.createElement("div");
      el.className = "ss-user-location-dot";
      el.setAttribute("aria-label", "La tua posizione attuale");
      el.innerHTML = `<span class="ss-user-location-pulse"></span><span class="ss-user-location-core"></span>`;

      userLocationMarker = new atlas.HtmlMarker({
        htmlContent: el,
        position,
        anchor: "center",
      });
      mapInstance.markers.add(userLocationMarker);
    } else {
      userLocationMarker.setOptions({ position });
    }
  }

  function setUserLocation(longitude, latitude) {
    const lon = Number(longitude);
    const lat = Number(latitude);
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) return false;
    if (lon < -180 || lon > 180 || lat < -90 || lat > 90) return false;

    applyUserLocationMarker(lon, lat);
    return true;
  }

  function getUserLocation() {
    return lastUserLocation;
  }

  function resize() {
    if (mapInstance && isMapReady) {
      mapInstance.resize();
    }
  }

  window.StreetSignalMap = {
    init,
    setStyle,
    setReports,
    addReport,
    removeReport,
    focusReport,
    fitToReports,
    centerOn,
    getCenter,
    setUserLocation,
    getUserLocation,
    set3DMode,
    setPitch,
    rotateBy,
    is3DActive: () => is3DEnabled,
    getAuthHeaders,
    resize,
  };
})();
