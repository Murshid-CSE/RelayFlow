"use strict";

const get = (id) => document.getElementById(id);
const form = get("scenario-form");
const labels = {
  restart: "Server restart",
  standard: "Standard transfer",
  adaptive: "Adaptive chunks",
};
const formatter = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });

function bytes(value) {
  if (value < 1024) return `${formatter.format(value)} B`;
  if (value < 1024 ** 2) return `${formatter.format(value / 1024)} KiB`;
  return `${formatter.format(value / 1024 ** 2)} MiB`;
}

function state(value, label) {
  get("state").dataset.state = value;
  get("state-label").textContent = label;
}

function exactMetric(id, shortValue, exactValue) {
  get(id).textContent = shortValue;
  const exact = get(`${id}-exact`);
  exact.textContent = exactValue;
  exact.hidden = !exactValue;
}

function prepare(scenario, window) {
  get("report-caption").textContent = labels[scenario] + " · Window " + window;
  get("error").hidden = true;
  get("announcement").textContent = "";
  get("results").hidden = true;
  get("empty").hidden = false;
  delete get("empty").dataset.running;
  get("empty-title").textContent = "Ready for a run";
  get("empty-text").textContent = "Run the demo to see real transfer measurements, checkpoint activity, and file verification.";
  for (const id of ["size", "sent", "peak", "elapsed"]) exactMetric(id, "—", "");
}

function validResult(data, scenario, window) {
  const count = (value) => Number.isSafeInteger(value) && value >= 0;
  const fieldsValid = data && data.scenario === scenario && data.window === window &&
    count(data.size_bytes) && data.size_bytes > 0 && count(data.sent_bytes) &&
    count(data.peak_in_flight_chunks) && data.peak_in_flight_chunks > 0 &&
    data.peak_in_flight_chunks <= window &&
    count(data.peak_in_flight_bytes) && data.peak_in_flight_bytes > 0 &&
    data.peak_in_flight_bytes <= Math.min(data.size_bytes, 4 * 1024 ** 2) &&
    count(data.resubmitted_bytes) && data.sent_bytes === data.size_bytes + data.resubmitted_bytes &&
    Number.isFinite(data.elapsed_ms) && data.elapsed_ms >= 0 &&
    typeof data.sha256 === "string" && /^[a-f0-9]{64}$/i.test(data.sha256) &&
    Array.isArray(data.events) && data.events.length &&
    data.events.every((event) => event && typeof event.label === "string" &&
      typeof event.detail === "string") &&
    data.events[data.events.length - 1].stage === "verified";
  if (!fieldsValid) return false;
  if (scenario !== "restart") {
    return data.resubmitted_bytes === 0 && data.verified_before_resume === null &&
      data.sent_after_resume === null;
  }
  return count(data.verified_before_resume) && count(data.sent_after_resume) &&
    data.verified_before_resume > 0 && data.sent_after_resume > 0 &&
    data.in_flight_at_crash_chunks === window &&
    count(data.in_flight_at_crash_bytes) && data.in_flight_at_crash_bytes > 0 &&
    count(data.checkpoint_bytes_before_crash) && data.checkpoint_bytes_before_crash > 0 &&
    data.checkpoint_bytes_before_crash <= data.verified_before_resume &&
    data.verified_before_resume <= data.in_flight_at_crash_bytes &&
    data.in_flight_at_crash_bytes <= data.peak_in_flight_bytes &&
    data.resubmitted_bytes === data.in_flight_at_crash_bytes - data.verified_before_resume &&
    data.verified_before_resume + data.sent_after_resume === data.size_bytes;
}

function showResult(data) {
  const chunks = data.peak_in_flight_chunks;
  exactMetric("peak", chunks + (chunks === 1 ? " chunk" : " chunks"), "Peak payload " + bytes(data.peak_in_flight_bytes));
  exactMetric("size", bytes(data.size_bytes), `${formatter.format(data.size_bytes)} bytes`);
  exactMetric("sent", bytes(data.sent_bytes), `${formatter.format(data.sent_bytes)} bytes`);
  const milliseconds = formatter.format(data.elapsed_ms);
  exactMetric("elapsed", data.elapsed_ms >= 1000
    ? `${formatter.format(data.elapsed_ms / 1000)} s` : `${milliseconds} ms`,
  data.elapsed_ms >= 1000 ? `${milliseconds} ms` : "");

  const recovered = data.scenario === "restart";
  get("recovery").hidden = !recovered;
  if (recovered) {
    const saved = data.verified_before_resume;
    get("crash-flight").textContent = data.in_flight_at_crash_chunks +
      (data.in_flight_at_crash_chunks === 1 ? " chunk · " : " chunks · ") + bytes(data.in_flight_at_crash_bytes);
    get("resubmitted").textContent = bytes(data.resubmitted_bytes);
    get("recovery-bar").max = data.size_bytes;
    get("recovery-bar").value = saved;
    get("saved-percent").textContent = `${formatter.format(100 * saved / data.size_bytes)}% already verified`;
    get("verified").textContent = `${bytes(saved)} (${formatter.format(saved)} B)`;
    get("after").textContent = `${bytes(data.sent_after_resume)} (${formatter.format(data.sent_after_resume)} B)`;
  }

  const events = data.events.map((event) => {
    const item = document.createElement("li");
    const label = document.createElement("strong");
    const detail = document.createElement("p");
    label.textContent = event.label;
    detail.textContent = event.detail;
    item.append(label, detail);
    return item;
  });
  get("timeline").replaceChildren(...events);
  get("hash").textContent = data.sha256.toLowerCase();
  get("copy").textContent = "Copy hash";
  get("copy").hidden = !navigator.clipboard;
  get("empty").hidden = true;
  get("results").hidden = false;
  state("complete", "Verified");
  get("announcement").textContent = recovered
    ? `Transfer verified. The client sent ${formatter.format(data.sent_after_resume)} bytes after the restart.`
    : "Transfer complete. The output file hash matched the input.";
}

function selection() {
  return {
    scenario: form.querySelector('input[name="scenario"]:checked').value,
    window: Number(form.querySelector('input[name="window"]:checked').value),
  };
}

form.addEventListener("change", () => {
  const { scenario, window } = selection();
  prepare(scenario, window);
  state("ready", "Ready");
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (get("run").disabled) return;

  const { scenario, window } = selection();
  prepare(scenario, window);
  get("scenarios").disabled = true;
  get("windows").disabled = true;
  get("run").disabled = true;
  get("run-label").textContent = "Running…";
  get("empty").dataset.running = "true";
  get("empty-title").textContent = "Running the transfer";
  get("empty-text").textContent = "The demo server is running the scenario on a synthetic file.";
  get("announcement").textContent = `Running ${labels[scenario].toLowerCase()}.`;
  state("running", "Running");

  const controller = new AbortController();
  const coldStart = setTimeout(() => {
    const message = "The server may be waking up. This can take about a minute.";
    get("empty-text").textContent = message;
    get("announcement").textContent = message;
  }, 8000);
  const deadline = setTimeout(() => controller.abort(), 90000);

  try {
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario, window }),
      signal: controller.signal,
      cache: "no-store",
      credentials: "omit",
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const fallback = response.status === 429 ? "Another demo is running. Wait a moment and try again."
        : "The demo server is temporarily unavailable. Try again in a moment.";
      throw new Error(data && typeof data.error === "string" ? data.error : fallback);
    }
    if (!validResult(data, scenario, window)) {
      throw new Error("The server returned an incomplete report. Please try again.");
    }
    showResult(data);
  } catch (error) {
    get("empty").hidden = true;
    get("error-text").textContent = error.name === "AbortError"
      ? "The demo timed out. The server may have been waking up. Try again in a moment."
      : error instanceof TypeError
        ? "Could not connect to the demo server. Check your connection and try again."
        : error.message;
    get("error").hidden = false;
    state("error", "Try again");
  } finally {
    clearTimeout(coldStart);
    clearTimeout(deadline);
    get("scenarios").disabled = false;
    get("windows").disabled = false;
    get("run").disabled = false;
    get("run-label").textContent = "Run demo";
  }
});

get("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(get("hash").textContent);
    get("copy").textContent = "Copied";
    get("announcement").textContent = "Copied the verified SHA-256 hash.";
  } catch {
    get("copy").textContent = "Select hash to copy";
    get("announcement").textContent = "Could not copy automatically. Select the hash to copy it.";
  }
});

// Some browsers restore radio selections after reload, so derive the caption from the form.
window.addEventListener("pageshow", () => {
  if (get("state").dataset.state === "ready") {
    const selected = selection();
    prepare(selected.scenario, selected.window);
    get("run").disabled = false;
  }
});
