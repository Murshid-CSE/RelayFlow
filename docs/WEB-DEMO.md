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

The [transfer lab](https://relayflow-lab.onrender.com/) serves only `demo/static/` from a static site. Changing a scenario or window displays one of twelve [recorded measurements](../demo/static/recordings.json) from the Linux C++ engine. These runs use the demo’s 512 KiB payload. The separate 4 MiB benchmark at the top of the page links to its own raw data.

The [live service](https://relayflow-murshid.onrender.com/healthz) builds `Dockerfile.web` from the repository root and listens on the platform-provided `PORT`. The configured health check is `/healthz`. Local Docker runs use same-origin requests. In production the API allows credential-free requests from the exact lab origin. Deploy the API before pointing visitors to a new frontend origin.

One readiness check runs on page load. After inactivity [Render may need a minute or longer to start the live engine](https://render.com/docs/free). **Run live transfer** waits for a JSON readiness response, backs off during startup and respects the shared engine’s cooldown. The lab retries only disposable synthetic runs, with a two-minute budget and at most five POST attempts. A failed request leaves the recorded data labeled and visible. Only a validated API response gets the **Verified live** label.

## Reproduce the recordings

Build the image above, then run the following command from the repository root. Review the output before replacing `demo/static/recordings.json`. Elapsed times vary by host. The runner verifies the output against the input and the C++ client's SHA-256 before emitting a report.

```sh
docker run --rm --network none --entrypoint python3 relayflow-web -B demo/record.py > recordings.json
```

## Check the hosted lab

The browser test runs all twelve combinations against a deployment you control. It checks the recorded and live states, file digest, recovery measurements and layout on desktop and mobile.

```sh
node --test tests/engine.test.cjs
npm install --no-save --no-package-lock playwright-core
npx playwright-core install chromium
node tests/hosted_demo.cjs https://relayflow-lab.onrender.com/
```
