const REFRESH_INTERVAL_MS = 5 * 60 * 1000;
const PROVIDER_ORDER = ["openai", "anthropic", "groq", "huggingface", "cloudflare"];
const PROVIDER_NAMES = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  groq: "Groq",
  huggingface: "Hugging Face",
  cloudflare: "Cloudflare",
};
const STATUS_LABELS = {
  none: "Reported operational",
  minor: "Minor disruption reported",
  major: "Major disruption reported",
  critical: "Critical disruption reported",
  maintenance: "Maintenance reported",
};
const INACTIVE_STATUSES = new Set(["resolved", "completed", "closed", "postmortem"]);

function setText(elementId, text) {
  document.getElementById(elementId).textContent = text;
}

function formatTime(value) {
  if (!value) return "Not reported";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "Invalid provider timestamp";
  return parsed.toISOString().replace("T", " ").replace(".000Z", " UTC");
}

function providerCard(providerId, provider = {}) {
  const card = document.createElement("article");
  card.className = "provider-card";
  const name = document.createElement("span");
  name.className = "provider-name";
  name.textContent = provider.name || PROVIDER_NAMES[providerId] || providerId;

  const state = document.createElement("div");
  const indicator = provider.summary_available ? provider.status : null;
  const label = indicator ? STATUS_LABELS[indicator] : "Status unavailable";
  const stateClass = indicator === "none"
    ? "state-operational"
    : ["minor", "maintenance"].includes(indicator)
      ? "state-incident"
      : ["major", "critical"].includes(indicator)
        ? "state-critical"
        : "state-unknown";
  state.className = `provider-state ${stateClass}`;
  const dot = document.createElement("span");
  dot.className = "state-dot";
  const stateText = document.createElement("span");
  stateText.textContent = label;
  state.append(dot, stateText);

  const meta = document.createElement("div");
  meta.className = "provider-meta";
  const incidentAvailability = provider.incidents_available
    ? `${provider.active_incident_count ?? 0} active incident${provider.active_incident_count === 1 ? "" : "s"}`
    : "Incident feed unavailable";
  meta.textContent = `${incidentAvailability}${provider.availability === "partial" ? " · partial data" : ""}`;
  if (Array.isArray(provider.errors) && provider.errors.length) {
    const error = document.createElement("div");
    error.className = "provider-meta provider-error";
    error.textContent = provider.errors[0];
    meta.append(document.createElement("br"), error);
  }

  const link = document.createElement("a");
  link.className = "provider-link";
  link.href = provider.status_page_url || "#";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = "Official status page ↗";
  card.append(name, state, meta, link);
  return card;
}

function renderProviders(latest) {
  const grid = document.getElementById("providers");
  grid.replaceChildren();
  for (const providerId of PROVIDER_ORDER) {
    grid.append(providerCard(providerId, latest.providers?.[providerId]));
  }
  const coverage = latest.provider_coverage || {};
  setText(
    "coverage",
    `${coverage.summary_available || 0} / ${coverage.total || 5} summaries · ${coverage.incident_feeds_available || 0} incident feeds`,
  );
}

function renderRisk(latest) {
  const risk = latest.risk_level || "unknown";
  const badge = document.getElementById("risk-level");
  badge.className = `risk ${risk}`;
  badge.textContent = {
    reported_operational: "Reported operational",
    elevated: "Elevated provider reports",
    critical: "Critical provider report",
    unknown: "Data unavailable",
  }[risk] || "Risk unknown";
  const coverage = latest.provider_coverage || {};
  setText(
    "risk-detail",
    `${coverage.summary_available || 0} of ${coverage.total || 5} status APIs and ${coverage.incident_feeds_available || 0} incident feeds available · ${latest.data_status || "unavailable"} data`,
  );
  setText("as-of", latest.as_of ? `Observed ${formatTime(latest.as_of)}` : "No observation recorded");
}

function renderHeatmap(points = []) {
  const heatmap = document.getElementById("heatmap");
  const days = document.getElementById("heatmap-days");
  heatmap.replaceChildren();
  days.replaceChildren();
  if (!points.length) {
    heatmap.setAttribute("aria-label", "Incident start data unavailable");
    return;
  }
  const max = Math.max(1, ...points.map((point) => point.incident_starts || 0));
  for (let row = 0; row < Math.ceil(points.length / 24); row += 1) {
    const date = points[row * 24]?.period_start;
    const day = document.createElement("span");
    day.textContent = date
      ? new Date(date).toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short" })
      : "";
    days.append(day);
  }
  for (const point of points) {
    const count = point.incident_starts || 0;
    const ratio = count / max;
    const level = count === 0 ? 0 : ratio <= 0.25 ? 1 : ratio <= 0.6 ? 2 : 3;
    const cell = document.createElement("span");
    cell.className = `heat-cell level-${level}`;
    cell.title = `${formatTime(point.period_start)} · ${count} incident start${count === 1 ? "" : "s"}`;
    cell.setAttribute("aria-label", cell.title);
    heatmap.append(cell);
  }
}

function canonicalJSON(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJSON).join(",")}]`;
  if (value && typeof value === "object") {
    const keys = Object.keys(value).sort();
    return `{${keys.map((key) => `${JSON.stringify(key)}:${canonicalJSON(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

async function verifyHash(record) {
  if (!record || typeof record.sha256 !== "string" || !globalThis.crypto?.subtle) return false;
  const { sha256, ...payload } = record;
  const bytes = new TextEncoder().encode(canonicalJSON(payload));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const actual = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  return actual === sha256;
}

async function renderHistory(history) {
  const rows = document.getElementById("incident-rows");
  rows.replaceChildren();
  const latest = new Map();
  for (const record of history.records || []) {
    const previous = latest.get(record.event_id);
    if (!previous || record.revision > previous.revision) latest.set(record.event_id, record);
  }
  const records = [...latest.values()].sort((a, b) => (b.observed_at || "").localeCompare(a.observed_at || ""));
  if (!records.length) {
    const row = rows.insertRow();
    const cell = row.insertCell();
    cell.colSpan = 5;
    cell.className = "empty-state";
    cell.textContent = "No provider incident records have been collected.";
  } else {
    for (const record of records.slice(0, 100)) {
      const row = rows.insertRow();
      const providerCell = row.insertCell();
      providerCell.textContent = PROVIDER_NAMES[record.provider] || record.provider;
      const titleCell = row.insertCell();
      const link = document.createElement("a");
      link.href = record.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = record.title || "Incident title not supplied";
      titleCell.append(link);
      const statusCell = row.insertCell();
      statusCell.className = `status-label${INACTIVE_STATUSES.has((record.status || "").toLowerCase()) ? " resolved" : ""}`;
      statusCell.textContent = record.status || "Status not supplied";
      row.insertCell().textContent = formatTime(record.started_at);
      row.insertCell().textContent = String(record.revision);
    }
  }
  const hashes = await Promise.all((history.records || []).map(verifyHash));
  const valid = hashes.filter(Boolean).length;
  const total = hashes.length;
  setText(
    "integrity-detail",
    total ? `${valid} / ${total} incident revision hashes verified in browser` : "No incident records collected yet; no synthetic records included",
  );
  if (valid !== total) setText("integrity-detail", `${total - valid} of ${total} incident record hashes could not be verified`);
}

function renderConcurrent(incidents = [], dataStatus = "unavailable") {
  const list = document.getElementById("concurrent");
  list.replaceChildren();
  if (!incidents.length) {
    const message = document.createElement("p");
    message.className = "empty-state";
    message.textContent = dataStatus === "unavailable"
      ? "Concurrent incident status is unavailable until provider feeds are collected."
      : `No concurrent incidents returned by available feeds (${dataStatus} coverage).`;
    list.append(message);
    return;
  }
  for (const item of incidents) {
    const card = document.createElement("article");
    card.className = "concurrent-item";
    const marker = document.createElement("span");
    marker.className = "concurrent-marker";
    marker.textContent = "↔";
    const content = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = `${item.provider_ids.map((provider) => PROVIDER_NAMES[provider] || provider).join(" + ")} · potential temporal correlation`;
    const description = document.createElement("p");
    description.textContent = `${item.incident_ids.length} active provider-reported incident${item.incident_ids.length === 1 ? "" : "s"} observed at ${formatTime(item.observed_at)}. Temporal overlap only; no shared cause is inferred.`;
    content.append(title, description);
    card.append(marker, content);
    list.append(card);
  }
}

function drawTrend(canvas, points) {
  const context = canvas.getContext("2d");
  const ratio = window.devicePixelRatio || 1;
  const width = Math.max(240, canvas.clientWidth);
  const height = 170;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  context.scale(ratio, ratio);
  context.clearRect(0, 0, width, height);
  const left = 32;
  const right = 8;
  const top = 14;
  const bottom = 25;
  const chartHeight = height - top - bottom;
  const chartWidth = width - left - right;
  const values = points.map((point) => point.average_active_incidents).filter(Number.isFinite);
  if (!values.length) {
    context.fillStyle = "#566579";
    context.font = "11px sans-serif";
    context.fillText("No observations collected for this period.", 8, 84);
    return;
  }
  const max = Math.max(1, ...values);
  context.strokeStyle = "#dbe2ea";
  context.fillStyle = "#566579";
  context.font = "9px monospace";
  for (let tick = 0; tick <= 2; tick += 1) {
    const y = top + chartHeight * tick / 2;
    context.beginPath();
    context.moveTo(left, y);
    context.lineTo(width - right, y);
    context.stroke();
    context.fillText((max * (1 - tick / 2)).toFixed(0), 5, y + 3);
  }
  const slot = chartWidth / points.length;
  points.forEach((point, index) => {
    const value = point.average_active_incidents;
    const barHeight = Number.isFinite(value) ? Math.max(2, value / max * chartHeight) : 0;
    const x = left + index * slot + slot * 0.18;
    if (Number.isFinite(value)) {
      context.fillStyle = point.coverage_percent === 100 ? "#2674a7" : "#a6b7c8";
      context.fillRect(x, top + chartHeight - barHeight, Math.max(1, slot * 0.64), barHeight);
    }
    if (point.period_start) {
      const date = new Date(point.period_start);
      const label = points.length > 10
        ? date.toLocaleTimeString("en-US", { timeZone: "UTC", hour: "2-digit", hour12: false })
        : date.toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short" });
      if (points.length <= 10 || index % 4 === 0) {
        context.fillStyle = "#566579";
        context.fillText(label, x - 2, height - 7);
      }
    }
  });
  const partial = points.filter(
    (point) => Number.isFinite(point.average_active_incidents) && point.coverage_percent < 100,
  ).length;
  canvas.title = `${values.length} populated intervals; ${partial} with partial provider coverage; average active provider-reported incidents`;
}

async function loadDashboard() {
  try {
    const latestResponse = await fetch("./data/latest.json", { cache: "no-store" });
    if (!latestResponse.ok) throw new Error("Current provider status data is unavailable.");
    const latest = await latestResponse.json();
    window.garpLatest = latest;
    renderRisk(latest);
    renderProviders(latest);
    renderHeatmap(latest.hourly_incident_density || []);
    renderConcurrent(latest.correlation_signals || [], latest.data_status);
    drawTrend(document.getElementById("trend-24h"), latest.trends?.["24_hours"] || []);
    drawTrend(document.getElementById("trend-7d"), latest.trends?.["7_days"] || []);
    const historyResponse = await fetch("./data/incidents.json", { cache: "no-store" });
    if (historyResponse.ok) {
      await renderHistory(await historyResponse.json());
    } else {
      const rows = document.getElementById("incident-rows");
      rows.replaceChildren();
      const row = rows.insertRow();
      const cell = row.insertCell();
      cell.colSpan = 5;
      cell.className = "empty-state";
      cell.textContent = "Incident history archive is unavailable.";
      setText("integrity-detail", "Historical records are currently unavailable.");
    }
  } catch (error) {
    setText("risk-level", "Data unavailable");
    document.getElementById("risk-level").className = "risk unknown";
    setText("risk-detail", error.message);
    setText("as-of", "No successful collection is available");
    setText("integrity-detail", "Historical records are not currently available.");
  }
}

loadDashboard();
window.addEventListener("resize", () => {
  const latest = window.garpLatest;
  if (latest) {
    drawTrend(document.getElementById("trend-24h"), latest.trends?.["24_hours"] || []);
    drawTrend(document.getElementById("trend-7d"), latest.trends?.["7_days"] || []);
  }
});
setInterval(loadDashboard, REFRESH_INTERVAL_MS);
