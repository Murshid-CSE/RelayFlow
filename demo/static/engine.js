"use strict";

// The hosted UI is static. The Docker and localhost demos remain self-contained.
const engine = (() => {
  const remote = location.origin === "https://relayflow-lab.onrender.com";
  const base = remote ? "https://relayflow-murshid.onrender.com" : "";
  const status = document.getElementById("engine-status");
  const options = { cache: "no-store", credentials: "omit", redirect: "error" };
  let pending = null;

  function indicate(mode, message) {
    status.dataset.mode = mode;
    status.textContent = message;
  }

  // Bound the entire request, including reading the response body.
  async function request(path, timeout, init = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(base + path, { ...options, ...init, signal: controller.signal });
      const data = await response.json().catch(() => null);
      return { code: response.status, data, retry: Number(response.headers.get("Retry-After")) };
    } catch (error) {
      // A gateway failure can arrive without CORS headers.
      if (error.name === "AbortError" || error instanceof TypeError) return { code: 0 };
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  function ready() {
    if (!pending) {
      pending = request("/healthz", 12000)
        .then(({ code, data }) => code === 200 && data?.status === "ok")
        .finally(() => { pending = null; });
    }
    return pending;
  }

  // Warm the service once on a real visit. No periodic keep-alive requests.
  function warm() {
    indicate("waiting", "Checking the transfer engine…");
    ready().then(ok => {
      if (!document.getElementById("run").disabled) {
        if (ok) indicate("warm", "Engine connected");
        else indicate("waiting", "Live engine starting. Select Run live transfer to connect.");
      }
    });
  }

  async function run(selection, progress) {
    const end = Date.now() + 120000;
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
    let delay = 1000;
    let posts = 0;
    while (Date.now() + 12000 < end && posts < 5) {
      if (navigator.onLine === false) throw new Error("You are offline. Reconnect and run the demo again.");
      let wait = delay;
      let message = "Starting the engine. The first run can take a minute or longer. Retrying automatically.";
      if (await ready()) {
        const remaining = end - Date.now();
        if (remaining <= 0) break;
        progress("running", "Running the transfer", "Testing a synthetic file on the C++ engine.");
        indicate("warm", "Engine connected");
        posts++;
        const { code, data, retry } = await request("/api/run", Math.min(30000, remaining), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(selection),
        });
        if (code === 200 && data) return data;
        if (code === 429) {
          wait = Math.max(2000, Math.min(10000, (retry || 3) * 1000));
          message = "The shared engine is busy. Your run will retry automatically.";
        } else if (![0, 200, 502, 503, 504].includes(code)) {
          throw new Error(data?.error || "The engine could not complete this run. Please try again.");
        }
        // Only a disposable synthetic scenario can be replayed. Never retry a file upload.
      }
      if (posts >= 5 || Date.now() + wait >= end) break;
      indicate("waiting", message);
      progress("waiting", "Connecting to the engine", message);
      await sleep(wait);
      delay = Math.min(6000, delay * 2);
    }
    throw new Error("The engine is still unavailable. Try another live run when the service is available.");
  }

  return { warm, run, indicate };
})();
