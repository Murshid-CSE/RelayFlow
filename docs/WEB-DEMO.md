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

Use the repository root as the Docker build context, `Dockerfile.web` as the build file, and `/healthz` as the HTTP health check. The web command reads the hosting platform's `PORT` variable. A free Render instance can sleep after inactivity, so the first visit may need time to wake the service. [Render free instances](https://render.com/docs/free)
