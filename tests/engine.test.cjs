"use strict";
// Deterministic browser network faults. Browser and Docker suites exercise the real payload.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const script = fs.readFileSync(path.join(__dirname, "../demo/static/engine.js"), "utf8");
const site = "https://relayflow-lab.onrender.com";
const api = "https://relayflow-murshid.onrender.com";
const selection = { scenario: "restart", window: 4 };

test("all twelve recordings match the live report schema and synthetic payload", () => {
  const samples = require("../demo/static/recordings.json");
  const app = fs.readFileSync(path.join(__dirname, "../demo/static/app.js"), "utf8");
  const validate = vm.runInNewContext(app.slice(app.indexOf("function validResult"), app.indexOf("function showResult")) + "\nvalidResult");
  const payload = Buffer.alloc(512 * 1024);
  for (let i = 0; i < payload.length; i++) payload[i] = i % 256;
  const expected = require("node:crypto").createHash("sha256").update(payload).digest("hex");
  for (const scenario of ["restart", "standard", "adaptive"]) {
    for (const window of [1, 2, 4, 8]) {
      const sample = samples[scenario][window];
      assert.equal(validate(sample, scenario, window), true);
      assert.equal(sample.sha256, expected);
    }
  }
});

function setup(queue, origin = site) {
  const calls = [], waits = [];
  let elapsed = 0;
  const sandbox = {
    location: { origin }, navigator: { onLine: true }, AbortController, TypeError,
    document: { getElementById: () => ({ dataset: {} }) },
    Date: { now: () => elapsed },
    setTimeout(fn, ms) {
      if (ms < 12000) { waits.push(ms); elapsed += ms; fn(); }
    },
    clearTimeout() {},
    async fetch(url, init) {
      calls.push(url);
      assert.equal(init.credentials, "omit");
      if (init.method === "POST") assert.deepEqual(JSON.parse(init.body), selection);
      const next = queue.shift();
      if (next === "offline") throw new TypeError("No CORS response");
      const code = next ?? 502;
      return {
        status: code === "html" ? 200 : code, headers: { get: () => code === 429 ? "3" : null },
        json: async () => {
          if (code === "html") throw new SyntaxError();
          if (code === 400) return { error: "Invalid scenario" };
          if (code === 200) return url.endsWith("/healthz") ? { status: "ok" } : { ok: true };
          return null;
        }
      };
    }
  };
  const engine = vm.runInNewContext(script + "\nengine", sandbox);
  return { calls, waits, run: () => engine.run(selection, () => {}), warm: engine.warm };
}

test("a cold or HTML gateway response never serves as a health check", async () => {
  const { run, calls, waits } = setup(["offline", 502, "html", 200, 200]);
  assert.equal((await run()).ok, true);
  assert.deepEqual(waits, [1000, 2000, 4000]);
  assert.deepEqual(calls, [...Array(4).fill(api + "/healthz"), api + "/api/run"]);
});

test("share the page-load probe and respect a busy engine's Retry-After", async () => {
  const { warm, run, calls, waits } = setup([200, 429, 200, 200]);
  warm();
  await run();
  assert.deepEqual(waits, [3000]);
  assert.equal(calls.length, 4);
});

test("recover from a lost gateway response, keeping local Docker calls relative", async () => {
  const { run, calls } = setup([200, 503, 200, 200], "http://localhost:10000");
  await run();
  assert.deepEqual(calls, ["/healthz", "/api/run", "/healthz", "/api/run"]);
});

test("return a useful input error immediately", async () => {
  const { run, calls } = setup([200, 400]);
  await assert.rejects(run, /Invalid scenario/);
  assert.equal(calls.length, 2);
});

test("a prolonged outage has a bounded wait and no transfers", async () => {
  const { run, calls, waits } = setup([]);
  await assert.rejects(run, /still unavailable/);
  assert.ok(calls.length <= 22 && calls.every(url => url.endsWith("/healthz")));
  assert.ok(waits.reduce((a, b) => a + b) <= 120000);
});

test("stop after five failed attempts to start a synthetic run", async () => {
  const { run, calls } = setup(Array(8).fill([200, 504]).flat());
  await assert.rejects(run, /still unavailable/);
  assert.equal(calls.filter(url => url.endsWith("/api/run")).length, 5);
});
