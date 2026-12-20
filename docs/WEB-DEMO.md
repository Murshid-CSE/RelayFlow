# RelayFlow browser demo

The browser demo is an HTTP wrapper around the existing C++ client and server. Select a scenario to run a new synthetic transfer. The restart scenario stops a local RelayFlow server after a durable acknowledgement, starts another server against the same checkpoint directory, and reports how many verified bytes the next client skipped.

Each run uses generated data and temporary storage inside the service. The public API accepts the name of a preset scenario. All RelayFlow TCP connections stay on the service's loopback interface. There are no accounts, file uploads, or configurable remote transfer targets.

## Run locally in Docker

```sh
docker build -f Dockerfile.web -t relayflow-web .
docker run --rm -p 127.0.0.1:10000:10000 relayflow-web
```

Open [localhost on port 10000](http://127.0.0.1:10000). The original command-line build and tests are unchanged.

## Validate the web demo

```sh
docker run --rm --network none --entrypoint python3 relayflow-web -B demo/smoke.py
```

This runs the real engine and checks the three scenarios over HTTP, along with input limits and the cooldown after a transfer.

## Hosting

Use the repository root as the Docker build context, `Dockerfile.web` as the build file, and `/healthz` as the HTTP health check. The web command reads the hosting platform's `PORT` variable. A free Render instance can sleep after inactivity, so the first visit may need time to wake the service. [Render free instances](https://render.com/docs/free)
