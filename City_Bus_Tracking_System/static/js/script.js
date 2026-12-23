/* ==========================================================================
   CityTrack — Shared Frontend Interactivity
   Handles mobile nav, homepage search tabs, stop swapping & alert forms.
   ========================================================================== */

document.addEventListener("DOMContentLoaded", () => {
  initMobileNav();
  initSearchTabs();
  initSwapButtons();
  initAlertsPage();
});

function initMobileNav() {
  const toggle = document.getElementById("nav-toggle");
  const links = document.getElementById("nav-links");
  if (!toggle || !links) return;

  toggle.addEventListener("click", () => {
    const isOpen = links.classList.toggle("open");
    toggle.setAttribute("aria-expanded", String(isOpen));
  });
}

function initSearchTabs() {
  const tabs = document.querySelectorAll(".search-tab");
  if (!tabs.length) return;

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const targetId = tab.dataset.target;
      tabs.forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));

      tab.classList.add("active");
      const targetPanel = document.getElementById(targetId);
      if (targetPanel) targetPanel.classList.add("active");
    });
  });
}

function initSwapButtons() {
  const swapBtn = document.getElementById("swap-stops-btn");
  if (!swapBtn) return;

  swapBtn.addEventListener("click", () => {
    const source = document.getElementById("search-source");
    const destination = document.getElementById("search-destination");
    if (!source || !destination) return;
    const temp = source.value;
    source.value = destination.value;
    destination.value = temp;
  });
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function formatTimestamp(isoString) {
  if (!isoString) return "—";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
}

function showFeedback(element, type, message) {
  if (!element) return;
  const icon =
    type === "success"
      ? "fa-circle-check"
      : type === "error"
      ? "fa-circle-exclamation"
      : "fa-circle-info";
  element.className = `alert-box alert-${type}`;
  element.innerHTML = `<i class="fa-solid ${icon}"></i><span>${escapeHtml(message)}</span>`;
  element.classList.remove("hidden");
}

/* --------------------------------------------------------------------------
   Alerts Page: Dynamic Stop Dropdown + Subscribe + Unsubscribe + Logs
   -------------------------------------------------------------------------- */
function initAlertsPage() {
  const form = document.getElementById("alert-subscribe-form");
  if (!form) return;

  const busSelect = document.getElementById("alert-bus");
  const stopSelect = document.getElementById("alert-stop");
  const emailInput = document.getElementById("alert-email");
  const submitBtn = document.getElementById("alert-submit-btn");
  const feedback = document.getElementById("alert-feedback");
  const subsBody = document.getElementById("subscriptions-body");
  const logsContainer = document.getElementById("notification-logs-container");

  async function loadStopsForBus(busNumber) {
    stopSelect.innerHTML = `<option value="">Loading stops...</option>`;
    stopSelect.disabled = true;

    if (!busNumber) {
      stopSelect.innerHTML = `<option value="">Select a bus first</option>`;
      return;
    }

    try {
      const resp = await fetch(`/api/stops?bus_number=${encodeURIComponent(busNumber)}`);
      const data = await resp.json();
      if (!resp.ok || !data.stops || !data.stops.length) {
        stopSelect.innerHTML = `<option value="">No stops available</option>`;
        return;
      }
      stopSelect.innerHTML = `<option value="">Choose destination stop...</option>`;
      data.stops.forEach((stop) => {
        const opt = document.createElement("option");
        opt.value = stop.stop_name;
        opt.textContent = `${stop.stop_order}. ${stop.stop_name}`;
        stopSelect.appendChild(opt);
      });
      stopSelect.disabled = false;
    } catch {
      stopSelect.innerHTML = `<option value="">Error loading stops</option>`;
    }
  }

  async function refreshAlertsData() {
    try {
      const resp = await fetch("/api/alerts");
      const data = await resp.json();
      if (!resp.ok) return;

      renderSubscriptions(data.subscriptions || []);
      renderLogs(data.notification_logs || []);
    } catch {
      // Keep existing server-rendered state on transient error
    }
  }

  function renderSubscriptions(subscriptions) {
    if (!subsBody) return;
    if (!subscriptions.length) {
      subsBody.innerHTML = `
        <tr>
          <td colspan="5" style="text-align:center;color:#64748b;padding:22px;">
            No arrival alert subscriptions yet. Use the form to subscribe.
          </td>
        </tr>`;
      return;
    }

    subsBody.innerHTML = subscriptions
      .map((sub) => {
        const statusClass =
          (sub.status || "").toLowerCase().includes("pending") ? "status-pending" : "status-active";
        return `
          <tr>
            <td><strong>${escapeHtml(sub.bus_number)}</strong></td>
            <td>${escapeHtml(sub.destination_stop)}</td>
            <td>${escapeHtml(sub.email)}</td>
            <td><span class="status-badge ${statusClass}">${escapeHtml(sub.status || "Active")}</span></td>
            <td>
              <button type="button" class="btn btn-danger-outline btn-sm unsubscribe-btn" data-id="${escapeHtml(sub.subscription_id)}">
                <i class="fa-solid fa-trash"></i> Remove
              </button>
            </td>
          </tr>`;
      })
      .join("");

    attachUnsubscribeHandlers();
  }

  function renderLogs(logs) {
    if (!logsContainer) return;
    if (!logs.length) {
      logsContainer.innerHTML = `
        <p style="color:#64748b;font-size:0.9rem;margin:0;">
          No simulated notifications logged yet. Subscribe to a bus and run GPS tracking to see alerts trigger automatically when the bus approaches your stop.
        </p>`;
      return;
    }

    logsContainer.innerHTML = logs
      .map(
        (log) => `
        <div class="log-item">
          <div>${escapeHtml(log.message)}</div>
          <div class="log-meta">
            <span><i class="fa-solid fa-envelope"></i> ${escapeHtml(log.email)}</span>
            <span><i class="fa-regular fa-clock"></i> ${escapeHtml(formatTimestamp(log.timestamp))}</span>
          </div>
        </div>`
      )
      .join("");
  }

  function attachUnsubscribeHandlers() {
    document.querySelectorAll(".unsubscribe-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const subId = btn.dataset.id;
        if (!subId) return;
        btn.disabled = true;
        try {
          const resp = await fetch(`/api/alerts/${encodeURIComponent(subId)}`, {
            method: "DELETE",
          });
          const data = await resp.json();
          if (!resp.ok) {
            showFeedback(feedback, "error", data.error || "Unable to remove subscription.");
            btn.disabled = false;
            return;
          }
          showFeedback(feedback, "success", data.message || "Subscription removed.");
          refreshAlertsData();
        } catch {
          showFeedback(feedback, "error", "Network error while removing subscription.");
          btn.disabled = false;
        }
      });
    });
  }

  busSelect.addEventListener("change", () => loadStopsForBus(busSelect.value));

  if (busSelect.value) {
    loadStopsForBus(busSelect.value);
  }
  attachUnsubscribeHandlers();

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = (emailInput.value || "").trim();
    const busNumber = busSelect.value;
    const destinationStop = stopSelect.value;

    const emailPattern = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;
    if (!busNumber) {
      showFeedback(feedback, "error", "Please select a bus number.");
      return;
    }
    if (!destinationStop) {
      showFeedback(feedback, "error", "Please select a destination stop.");
      return;
    }
    if (!emailPattern.test(email)) {
      showFeedback(feedback, "error", "Please enter a valid email address.");
      return;
    }

    submitBtn.disabled = true;
    const originalText = submitBtn.innerHTML;
    submitBtn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> Subscribing...`;

    try {
      const resp = await fetch("/api/alerts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          bus_number: busNumber,
          destination_stop: destinationStop,
          email,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        showFeedback(feedback, "error", data.error || "Could not create alert subscription.");
      } else {
        showFeedback(feedback, "success", data.message || "Subscribed successfully!");
        emailInput.value = "";
        refreshAlertsData();
      }
    } catch {
      showFeedback(feedback, "error", "Network error. Please make sure the server is running.");
    } finally {
      submitBtn.disabled = false;
      submitBtn.innerHTML = originalText;
    }
  });
}
