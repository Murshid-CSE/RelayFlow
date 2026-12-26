"use strict";

// Run against your own deployment: node tests/hosted_demo.cjs https://your-demo.example
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { setTimeout: sleep } = require("node:timers/promises");
const { chromium, devices } = require("playwright-core");

// Reconstruct the synthetic file independently of the server's report.
const payload = Buffer.alloc(512 * 1024);
for (let i = 0; i < payload.length; i++) payload[i] = i % 256;
const digest = createHash("sha256").update(payload).digest("hex");
const profiles = [
  ["desktop", { viewport: { width: 1366, height: 768 } }, [1, 4]],
  ["mobile", devices["Pixel 5"], [2, 8]],
];
const stages = {
  standard: ["setup", "transfer", "verified"],
  restart: ["setup", "checkpoint", "interrupted", "resumed", "verified"],
  adaptive: ["setup", "adaptive", "verified"],
};

async function checkWidth(page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(overflow <= 1, `Page overflows by ${overflow}px`);
}

async function run(page, scenario, window, touch) {
  const press = selector => touch ? page.tap(selector) : page.click(selector);
  await press(`input[name="scenario"][value="${scenario}"] + span`);
  await press(`input[name="window"][value="${window}"] + span`);
  await page.locator('#state[data-state="recorded"]').waitFor();
  assert.equal(await page.innerText("#report-title"), "Recorded transfer");
  assert.ok((await page.innerText("#report-caption")).endsWith("Window " + window));

  // Record all attempts. A cold service may need to wake up before the run succeeds.
  const responses = [];
  const record = response => {
    if (response.request().method() === "POST" && new URL(response.url()).pathname === "/api/run") {
      responses.push(response);
    }
  };
  page.on("response", record);
  try {
    await press("#run");
    await page.locator('#state[data-state="complete"], #error:visible').first().waitFor({ timeout: 150000 });
  } finally {
    page.off("response", record);
  }
  const status = responses.map(response => response.status()).join(", ");
  assert.equal(await page.isVisible("#error"), false, `HTTP [${status}] ${await page.textContent("#error-text")}`);
  assert.equal(await page.getAttribute("#state", "data-state"), "complete");
  assert.equal(await page.innerText("#report-title"), "Live transfer");
  assert.ok(await page.isEnabled("#run"));
  assert.ok(responses.at(-1)?.ok(), `No successful transfer response. HTTP [${status}]`);
  const report = await responses.at(-1).json();
  assert.equal(report.scenario, scenario);
  assert.equal(report.window, window);
  assert.equal(report.size_bytes, payload.length);
  assert.equal(report.sha256, digest);
  assert.equal(await page.innerText("#hash"), digest);
  assert.ok(report.peak_in_flight_chunks > 0 && report.peak_in_flight_chunks <= window);
  assert.deepEqual(report.events.map(event => event.stage), stages[scenario]);
  assert.deepEqual(await page.locator("#timeline li strong").allTextContents(), report.events.map(event => event.label));
  assert.equal(await page.isVisible("#recovery"), scenario === "restart");
  if (scenario === "restart") {
    const { verified_before_resume: saved, sent_after_resume: sent } = report;
    assert.ok(saved > 0 && sent > 0 && saved + sent === payload.length);
    assert.equal(report.in_flight_at_crash_chunks, window);
    assert.equal(report.sent_bytes, payload.length + report.resubmitted_bytes);
    assert.equal(await page.getAttribute("#recovery-bar", "value"), String(saved));
    for (const [id, value] of [["verified", saved], ["after", sent]]) {
      assert.ok((await page.innerText("#" + id)).includes(`(${value.toLocaleString("en-US")} B)`));
    }
  } else {
    assert.equal(report.sent_bytes, payload.length);
  }
  await checkWidth(page);
  console.log(`  Verified ${scenario} window ${window} — HTTP [${status}], ${report.elapsed_ms} ms`);
}

async function main() {
  assert.ok(process.argv[2], "Pass the demo URL as the first argument.");
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
  try {
    let completed = 0;
    for (const [name, options, windows] of profiles) {
      const page = await browser.newPage(options);
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      const response = await page.goto(process.argv[2], { waitUntil: "domcontentloaded", timeout: 90000 });
      assert.equal(response.status(), 200, `${name}: homepage unavailable`);
      await page.locator("#scenario-form").waitFor();
      await checkWidth(page);
      console.log(`${name} ${options.viewport.width} × ${options.viewport.height}`);
      for (const window of windows) {
        for (const scenario of Object.keys(stages)) {
          if (completed) await sleep(2400); // Respect the shared demo's cooldown.
          await run(page, scenario, window, options.hasTouch);
          completed++;
        }
      }
      assert.deepEqual(errors, [], "Uncaught browser errors");
      await page.close();
    }
    console.log(`${completed} anonymous browser runs passed.`);
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
