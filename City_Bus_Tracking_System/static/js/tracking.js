/* ==========================================================================
   CityTrack — Interactive Leaflet Map & Simulated GPS Tracking Controller
   ========================================================================== */

document.addEventListener("DOMContentLoaded", () => {
  const mapEl = document.getElementById("bus-map");
  if (!mapEl) return;

  const appMode = mapEl.dataset.mode || "demo";
  const busSelect = document.getElementById("track-bus-select");
  const stopSelect = document.getElementById("track-stop-select");
  const simulateBtn = document.getElementById("simulate-step-btn");
  const autoToggleBtn = document.getElementById("auto-refresh-btn");
  const errorBox = document.getElementById("tracking-error");

  const map = L.map("bus-map", { scrollWheelZoom: true }).setView([12.9716, 77.5946], 12);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);

  let routePolyline = null;
  let stopMarkersLayer = L.layerGroup().addTo(map);
  let busMarker = null;
  let currentBusNumber = busSelect ? busSelect.value : "";
  let hasFittedBounds = false;
  let autoRefreshActive = true;
  let pollTimer = null;

  const busIcon = L.divIcon({
    className: "",
    html: `<div class="bus-marker-icon" title="Tracked Bus"><i class="fa-solid fa-bus"></i></div>`,
    iconSize: [38, 38],
    iconAnchor: [19, 19],
  });

  function setError(message) {
    if (!errorBox) return;
    if (!message) {
      errorBox.classList.add("hidden");
      errorBox.innerHTML = "";
      return;
    }
    errorBox.className = "alert-box alert-error";
    errorBox.innerHTML = `<i class="fa-solid fa-circle-exclamation"></i><span>${escapeText(message)}</span>`;
    errorBox.classList.remove("hidden");
  }

  function escapeText(value) {
    const div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  }

  function formatStatusBadge(status) {
    const lower = (status || "").toLowerCase();
    const cls = lower.includes("delay") ? "status-delayed" : "status-ontime";
    return `<span class="status-badge ${cls}">${escapeText(status || "Running")}</span>`;
  }

  function updateStopDropdown(stops, selectedStop) {
    if (!stopSelect) return;
    const prevValue = selectedStop || stopSelect.value;
    stopSelect.innerHTML = `<option value="">Next Stop (Auto)</option>`;
    stops.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s.stop_name;
      opt.textContent = `${s.stop_order}. ${s.stop_name}`;
      if (prevValue && prevValue.toLowerCase() === s.stop_name.toLowerCase()) {
        opt.selected = true;
      }
      stopSelect.appendChild(opt);
    });
  }

  function updateMapAndPanels(data) {
    setError("");

    const coords = [Number(data.latitude), Number(data.longitude)];
    const stops = data.stops || [];

    // Draw route polyline
    const latLngs = stops.map((s) => [Number(s.latitude), Number(s.longitude)]);
    if (routePolyline) {
      routePolyline.setLatLngs(latLngs);
    } else if (latLngs.length) {
      routePolyline = L.polyline(latLngs, {
        color: "#1d72c8",
        weight: 5,
        opacity: 0.78,
        dashArray: "8, 6",
      }).addTo(map);
    }

    // Draw stop markers
    stopMarkersLayer.clearLayers();
    stops.forEach((s) => {
      const isNext = s.status === "Next Stop";
      const markerIcon = L.divIcon({
        className: "",
        html: `<div class="stop-marker-icon ${isNext ? "next" : ""}">${escapeText(s.stop_order)}</div>`,
        iconSize: [24, 24],
        iconAnchor: [12, 12],
      });
      const etaLabel = s.eta_minutes == null ? "Passed" : `${s.eta_minutes} min (est.)`;
      L.marker([s.latitude, s.longitude], { icon: markerIcon })
        .bindPopup(
          `<strong>${escapeText(s.stop_order)}. ${escapeText(s.stop_name)}</strong><br/>` +
            `Status: ${escapeText(s.status)}<br/>` +
            `Distance: ${Number(s.distance_km).toFixed(2)} km<br/>` +
            `ETA: ${escapeText(etaLabel)}`
        )
        .addTo(stopMarkersLayer);
    });

    // Draw/move bus marker
    const popupHtml =
      `<strong>Bus ${escapeText(data.bus_number)} (${escapeText(data.data_source)})</strong><br/>` +
      `Next Stop: ${escapeText(data.next_stop)}<br/>` +
      `ETA: ~${escapeText(data.next_stop_eta_minutes)} min<br/>` +
      `Coords: ${coords[0].toFixed(4)}, ${coords[1].toFixed(4)}`;

    if (busMarker) {
      busMarker.setLatLng(coords);
      busMarker.setPopupContent(popupHtml);
    } else {
      busMarker = L.marker(coords, { icon: busIcon, zIndexOffset: 1000 })
        .bindPopup(popupHtml)
        .addTo(map);
    }

    if (!hasFittedBounds && latLngs.length) {
      map.fitBounds(L.latLngBounds(latLngs), { padding: [44, 44] });
      hasFittedBounds = true;
    }

    // Populate KPI and detail panels
    const el = (id) => document.getElementById(id);
    if (el("kpi-bus-number")) el("kpi-bus-number").textContent = data.bus_number;
    if (el("kpi-next-stop")) el("kpi-next-stop").textContent = data.next_stop;
    if (el("kpi-eta")) {
      const targetEta = data.selected_stop_eta;
      if (targetEta && targetEta.eta_minutes != null) {
        el("kpi-eta").textContent = `~${targetEta.eta_minutes} min`;
        if (el("kpi-eta-label")) {
          el("kpi-eta-label").textContent = `ETA: ${targetEta.stop_name}`;
        }
      } else if (targetEta && targetEta.status === "Passed") {
        el("kpi-eta").textContent = "Passed";
        if (el("kpi-eta-label")) {
          el("kpi-eta-label").textContent = `Stop: ${targetEta.stop_name}`;
        }
      } else {
        el("kpi-eta").textContent = `~${data.next_stop_eta_minutes} min`;
        if (el("kpi-eta-label")) el("kpi-eta-label").textContent = "ETA to Next Stop";
      }
    }
    if (el("kpi-speed")) el("kpi-speed").textContent = `${Number(data.speed_kmph).toFixed(0)} km/h`;

    if (el("detail-source")) el("detail-source").textContent = data.source;
    if (el("detail-destination")) el("detail-destination").textContent = data.destination;
    if (el("detail-coords")) {
      el("detail-coords").textContent = `${coords[0].toFixed(5)}, ${coords[1].toFixed(5)}`;
    }
    if (el("detail-status")) el("detail-status").innerHTML = formatStatusBadge(data.status);
    if (el("detail-data-source")) {
      el("detail-data-source").textContent = data.data_source || "DEMO DATA";
    }
    if (el("detail-updated")) {
      const dt = new Date(data.timestamp);
      el("detail-updated").textContent = Number.isNaN(dt.getTime())
        ? data.timestamp
        : dt.toLocaleTimeString();
    }
    if (el("detail-distance")) {
      const target = data.selected_stop_eta;
      const dist = target ? target.distance_km : data.next_stop_distance_km;
      el("detail-distance").textContent = `${Number(dist).toFixed(2)} km`;
    }
    if (el("eta-disclaimer")) {
      el("eta-disclaimer").textContent = data.eta_disclaimer;
    }

    const alertLink = el("track-alert-link");
    if (alertLink) {
      alertLink.href = `/alerts?bus=${encodeURIComponent(data.bus_number)}`;
    }

    // Update stop selector without clearing user's choice
    updateStopDropdown(stops, stopSelect ? stopSelect.value : "");

    // Render stop-by-stop ETA table
    const tbody = el("eta-table-body");
    if (tbody) {
      tbody.innerHTML = stops
        .map((s) => {
          const badgeCls =
            s.status === "Next Stop"
              ? "status-delayed"
              : s.status === "Passed"
              ? "status-passed"
              : "status-demo";
          const etaText = s.eta_minutes == null ? "—" : `~${s.eta_minutes} min`;
          return `
            <tr>
              <td><strong>${escapeText(s.stop_order)}</strong></td>
              <td>${escapeText(s.stop_name)}</td>
              <td>${Number(s.distance_km).toFixed(2)} km</td>
              <td><strong>${escapeText(etaText)}</strong></td>
              <td><span class="status-badge ${badgeCls}">${escapeText(s.status)}</span></td>
            </tr>`;
        })
        .join("");
    }
  }

  async function fetchTracking({ simulate = false } = {}) {
    if (!currentBusNumber) return;
    const stopParam = stopSelect && stopSelect.value ? `&stop=${encodeURIComponent(stopSelect.value)}` : "";
    const simParam = simulate && appMode === "demo" ? "simulate=1" : "simulate=0";

    try {
      const resp = await fetch(
        `/api/tracking/${encodeURIComponent(currentBusNumber)}?${simParam}${stopParam}`
      );
      const data = await resp.json();
      if (!resp.ok) {
        setError(data.error || "Unable to fetch bus tracking data.");
        return;
      }
      updateMapAndPanels(data);
    } catch {
      setError("Network error while contacting the tracking API.");
    }
  }

  function startPolling() {
    stopPolling();
    if (!autoRefreshActive) return;
    pollTimer = setInterval(() => {
      fetchTracking({ simulate: appMode === "demo" });
    }, 5000);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  if (busSelect) {
    busSelect.addEventListener("change", () => {
      currentBusNumber = busSelect.value;
      hasFittedBounds = false;
      if (stopSelect) stopSelect.value = "";
      const url = new URL(window.location.href);
      url.searchParams.set("bus", currentBusNumber);
      window.history.replaceState({}, "", url.toString());
      fetchTracking({ simulate: false });
    });
  }

  if (stopSelect) {
    stopSelect.addEventListener("change", () => {
      fetchTracking({ simulate: false });
    });
  }

  if (simulateBtn) {
    simulateBtn.addEventListener("click", () => {
      fetchTracking({ simulate: true });
    });
  }

  if (autoToggleBtn) {
    autoToggleBtn.addEventListener("click", () => {
      autoRefreshActive = !autoRefreshActive;
      if (autoRefreshActive) {
        autoToggleBtn.innerHTML = `<i class="fa-solid fa-pause"></i> Pause Auto-Update`;
        autoToggleBtn.classList.remove("btn-primary");
        autoToggleBtn.classList.add("btn-outline");
        startPolling();
      } else {
        autoToggleBtn.innerHTML = `<i class="fa-solid fa-play"></i> Resume Auto-Update`;
        autoToggleBtn.classList.remove("btn-outline");
        autoToggleBtn.classList.add("btn-primary");
        stopPolling();
      }
    });
  }

  // Initial load + start periodic demo GPS polling
  fetchTracking({ simulate: false });
  startPolling();
});
