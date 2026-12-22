# RelayFlow browser demo

The browser demo is an HTTP wrapper around the C++ client and server. Select a scenario and a window of 1, 2, 4 or 8 chunks to run a synthetic transfer. The restart scenario interrupts a transfer after SQLite commits its first chunk and before the pending ACK arrives. A replacement receiver opens the same checkpoint directory. The results show what was in flight, what survived, and what the client resubmitted.

Each run uses generated data and temporary storage inside the service. The public API accepts a preset scenario and window. All RelayFlow TCP connections stay on the service's loopback interface. There are no accounts, file uploads, or configurable remote transfer targets.

## Run locally in Docker

```sh
docker build -f Dockerfile.web -t relayflow-web .
docker run --rm -p 127.0.0.1:10000:10000 relayflow-web
```

Open [localhost on port 10000](http://127.0.0.1:10000).

## Validate the web demo

```sh
docker run --rm --network none --entrypoint python3 relayflow-web -B demo/smoke.py
```

This runs the real engine and checks the three scenarios over HTTP, along with input limits and the cooldown after a transfer.

## Hosting

The [public lab](https://relayflow-lab.onrender.com/) is a free Render static site. Publish only `demo/static/` from the main branch. No build dependencies are required. The HTML, scripts, styles and documentation links are available independently of the engine. No secrets or binaries belong in this directory.

The separate [engine service](https://relayflow-murshid.onrender.com/healthz) uses `Dockerfile.web` from the repository root, the platform-provided `PORT` and an HTTP health check at `/healthz`. The local Docker image still serves both the UI and the API on the same origin. If either production host changes, update the exact origins in `demo/server.py`, `demo/static/engine.js`, the HTML content security policy and the smoke tests together. Deploy the API first.

On a real visit the UI makes one readiness request. A submitted run waits for a JSON health check, backs off during startup and respects a busy engine's cooldown. Only isolated synthetic runs can be retried. Up to five POST attempts share a time budget of about 110 seconds. No scheduled pings are needed. If the engine is unavailable, the page offers a retry and links to measured results. It never reports a local simulation as a successful live run. [Free instances can sleep after 15 minutes of inactivity](https://render.com/docs/free), and availability depends on Render and its free quotas.

## Test the hosted UI

Run the following from the repository root with Node.js 22 or newer. Use only a deployment you control. The browser suite makes twelve real transfers and waits between runs.

```sh
node --test tests/engine.test.cjs
npm install --no-save --no-package-lock playwright
npx playwright install chromium
node tests/hosted_demo.cjs https://relayflow-lab.onrender.com/
```

The suite exercises desktop Chromium and a touch-enabled phone viewport. It checks SHA-256 against a reconstructed 512 KiB input, restart accounting, reports and layout. Use a physical phone as an additional check when available.
