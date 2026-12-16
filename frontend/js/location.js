(() => {
  function getAzureMapsKey() {
    if (window.StreetSignalMap && typeof window.StreetSignalMap.getSubscriptionKey === "function") {
      return window.StreetSignalMap.getSubscriptionKey();
    }
    const key = window.STREETSIGNAL_CONFIG?.azureMapsSubscriptionKey;
    return typeof key === "string" && key.trim() ? key.trim() : null;
  }

  function getBrowserPosition(options) {
    return new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject, options);
    });
  }

  async function fetchIpLocationFallback() {
    const providers = [
      {
        url: "https://ipwho.is/",
        parse: (d) =>
          d && d.success !== false ? { lat: Number(d.latitude), lon: Number(d.longitude), city: d.city } : null,
      },
      {
        url: "https://ipapi.co/json/",
        parse: (d) => (d && !d.error ? { lat: Number(d.latitude), lon: Number(d.longitude), city: d.city } : null),
      },
    ];

    for (const provider of providers) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 3500);
      try {
        const res = await fetch(provider.url, { signal: controller.signal });
        if (!res.ok) continue;
        const data = await res.json();
        const parsed = provider.parse(data);
        if (parsed && Number.isFinite(parsed.lat) && Number.isFinite(parsed.lon)) {
          return { latitude: parsed.lat, longitude: parsed.lon, city: parsed.city || null };
        }
      } catch {
        // Prova il provider successivo.
      } finally {
        clearTimeout(timer);
      }
    }
    return null;
  }

  async function obtainCurrentPosition({ centerMap = true, zoom = 16 } = {}) {
    let result = null;

    if (navigator.geolocation && window.isSecureContext) {
      try {
        const pos = await getBrowserPosition({
          enableHighAccuracy: true,
          timeout: 6000,
          maximumAge: 30000,
        });
        result = {
          latitude: pos.coords.latitude,
          longitude: pos.coords.longitude,
          source: "gps",
        };
      } catch {
        try {
          const pos = await getBrowserPosition({
            enableHighAccuracy: false,
            timeout: 8000,
            maximumAge: 180000,
          });
          result = {
            latitude: pos.coords.latitude,
            longitude: pos.coords.longitude,
            source: "gps",
          };
        } catch {
          // Prosegue con fallback IP.
        }
      }
    }

    if (!result) {
      const ipLoc = await fetchIpLocationFallback();
      if (ipLoc) {
        result = {
          latitude: ipLoc.latitude,
          longitude: ipLoc.longitude,
          city: ipLoc.city,
          source: "ip",
        };
      }
    }

    if (!result) {
      const known = window.StreetSignalMap?.getUserLocation?.();
      const center = window.StreetSignalMap?.getCenter?.();
      const fallback = known || center || { latitude: 40.8518, longitude: 14.2681 };
      result = {
        latitude: fallback.latitude,
        longitude: fallback.longitude,
        source: "fallback",
      };
    }

    if (window.StreetSignalMap) {
      window.StreetSignalMap.setUserLocation(result.longitude, result.latitude);
      if (centerMap) {
        const targetZoom = result.source === "gps" ? zoom : Math.min(zoom, 14);
        window.StreetSignalMap.centerOn(result.longitude, result.latitude, targetZoom);
      }
    }

    return result;
  }

  async function searchStreets(query, signal) {
    const trimmed = query.trim();
    if (trimmed.length < 2) return [];

    const key = getAzureMapsKey();
    const center = window.StreetSignalMap?.getCenter?.();

    if (key) {
      try {
        const params = new URLSearchParams({
          "api-version": "1.0",
          "subscription-key": key,
          language: "it-IT",
          countrySet: "IT",
          typeahead: "true",
          limit: "6",
          query: trimmed,
        });
        if (center && Number.isFinite(center.latitude) && Number.isFinite(center.longitude)) {
          params.set("lat", String(center.latitude));
          params.set("lon", String(center.longitude));
        }
        const res = await fetch(`https://atlas.microsoft.com/search/address/json?${params.toString()}`, { signal });
        if (res.ok) {
          const data = await res.json();
          const results = Array.isArray(data.results) ? data.results : [];
          return results
            .filter((r) => r?.position && Number.isFinite(r.position.lat) && Number.isFinite(r.position.lon))
            .map((r) => {
              const addr = r.address || {};
              const street = addr.streetName || addr.freeformAddress || trimmed;
              const mainLabel = addr.freeformAddress || street;
              const subLabel = [addr.municipality, addr.countrySubdivision].filter(Boolean).join(", ");
              return {
                label: mainLabel,
                sublabel: subLabel,
                streetName: street,
                latitude: r.position.lat,
                longitude: r.position.lon,
              };
            });
        }
      } catch (err) {
        if (err?.name === "AbortError") throw err;
      }
    }

    // Fallback su OpenStreetMap Nominatim se Azure Maps Search non è disponibile.
    const nomParams = new URLSearchParams({
      format: "json",
      addressdetails: "1",
      countrycodes: "it",
      limit: "6",
      q: trimmed,
    });
    const nomRes = await fetch(`https://nominatim.openstreetmap.org/search?${nomParams.toString()}`, { signal });
    if (!nomRes.ok) return [];
    const nomData = await nomRes.json();
    return (Array.isArray(nomData) ? nomData : [])
      .map((item) => {
        const lat = Number(item.lat);
        const lon = Number(item.lon);
        if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
        const addr = item.address || {};
        const street = addr.road || addr.pedestrian || addr.suburb || item.display_name.split(",")[0];
        const city = addr.city || addr.town || addr.village || addr.municipality || "";
        return {
          label: street,
          sublabel: [city, addr.state].filter(Boolean).join(", "),
          streetName: street,
          latitude: lat,
          longitude: lon,
        };
      })
      .filter(Boolean);
  }

  async function reverseGeocodeRoad(latitude, longitude) {
    const key = getAzureMapsKey();
    if (key) {
      try {
        const params = new URLSearchParams({
          "api-version": "1.0",
          "subscription-key": key,
          language: "it-IT",
          query: `${latitude},${longitude}`,
        });
        const res = await fetch(`https://atlas.microsoft.com/search/address/reverse/json?${params.toString()}`);
        if (res.ok) {
          const data = await res.json();
          const addr = data?.addresses?.[0]?.address;
          if (addr) {
            return addr.streetName || addr.freeformAddress || null;
          }
        }
      } catch {
        // Fallback su Nominatim.
      }
    }

    try {
      const params = new URLSearchParams({
        format: "json",
        lat: String(latitude),
        lon: String(longitude),
      });
      const res = await fetch(`https://nominatim.openstreetmap.org/reverse?${params.toString()}`);
      if (res.ok) {
        const data = await res.json();
        const addr = data?.address;
        if (addr) {
          return addr.road || addr.pedestrian || addr.suburb || data.display_name?.split(",")[0] || null;
        }
      }
    } catch {
      // Ignora errori di rete nel reverse geocoding.
    }
    return null;
  }

  window.StreetSignalLocation = {
    obtainCurrentPosition,
    searchStreets,
    reverseGeocodeRoad,
  };
})();
