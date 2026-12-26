"""HTTP bridge for the synthetic RelayFlow demos."""

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from runner import Runner, RunnerError, SCENARIOS, WINDOWS


HERE = Path(__file__).resolve().parent
FRONTEND = "https://relayflow-lab.onrender.com"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class DemoServer(ThreadingHTTPServer):
    request_queue_size = 16
    daemon_threads = False

    def __init__(self, address, bin_dir, cert_script):
        self.bin_dir = bin_dir
        self.cert_script = cert_script
        self.demo_lock = threading.Lock()
        self.connection_slots = threading.BoundedSemaphore(12)
        self.next_run = 0
        static = HERE / "static"
        index = ((static / "index.html").read_bytes(), "text/html; charset=utf-8")
        js = ((static / "app.js").read_bytes(), "text/javascript; charset=utf-8")
        css = ((static / "style.css").read_bytes(), "text/css; charset=utf-8")
        self.pages = {
            "/": index,
            "/app.js": js, "/static/app.js": js,
            "/engine.js": ((static / "engine.js").read_bytes(), "text/javascript; charset=utf-8"),
            "/recordings.json": ((static / "recordings.json").read_bytes(), "application/json"),
            "/style.css": css, "/static/style.css": css,
        }
        super().__init__(address, DemoHandler)

    def process_request(self, request, client_address):
        if not self.connection_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(5)
            super().process_request(request, client_address)
        except Exception:
            self.connection_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connection_slots.release()

    def run_demo(self, scenario, window):
        # Generate disposable TLS keys for one local exercise.
        with tempfile.TemporaryDirectory(prefix="relayflow-web-certs-") as temp:
            certs = Path(temp) / "certs"
            subprocess.run(
                ["bash", str(self.cert_script), str(certs)],
                check=True,
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return Runner(self.bin_dir, certs).run(scenario, window)


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "RelayFlowDemo"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Keep request lines and visitor addresses out of demo logs.
        return

    def from_frontend(self):
        return self.headers.get_all("Origin") == [FRONTEND]

    def do_OPTIONS(self):
        # Permit only the credential-free JSON demo from the published static UI.
        names = self.headers.get("Access-Control-Request-Headers", "")
        if (self.path != "/api/run" or not self.from_frontend()
                or self.headers.get("Access-Control-Request-Method") != "POST"
                or any(h.strip().lower() != "content-type" for h in names.split(",") if h)):
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Unsupported preflight."})
            return
        self.respond(HTTPStatus.NO_CONTENT, b"", "text/plain")

    def respond(self, status, body, content_type, retry=None):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if status != HTTPStatus.NO_CONTENT:
            self.send_header("Content-Length", str(len(body)))
        if self.path.partition("?")[0] in ("/healthz", "/api/run"):
            self.send_header("Vary", "Origin")
            if self.from_frontend():
                self.send_header("Access-Control-Allow-Origin", FRONTEND)
                self.send_header("Access-Control-Expose-Headers", "Retry-After")
                if self.command == "OPTIONS" and status == HTTPStatus.NO_CONTENT:
                    self.send_header("Access-Control-Allow-Methods", "POST")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        if retry is not None:
            self.send_header("Retry-After", str(retry))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, value, retry=None):
        self.respond(status, json.dumps(value).encode(), "application/json", retry)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/healthz":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
        elif path in self.server.pages:
            body, content_type = self.server.pages[path]
            self.respond(HTTPStatus.OK, body, content_type)
        else:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})

    do_HEAD = do_GET

    def do_POST(self):
        if self.path != "/api/run":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        if self.headers.get("Sec-Fetch-Site") == "cross-site" and not self.from_frontend():
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Open the RelayFlow demo to launch a transfer."})
            return
        lengths = self.headers.get_all("Content-Length") or []
        if (
            self.headers.get_all("Transfer-Encoding")
            or len(lengths) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,2}", lengths[0])
            or int(lengths[0]) > 128
        ):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Send a short JSON scenario."})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send a JSON scenario."})
            return
        try:
            body = self.rfile.read(int(lengths[0]))
            if len(body) != int(lengths[0]):
                raise ValueError("Incomplete scenario JSON.")
            payload = json.loads(body)
        except (OSError, UnicodeError, ValueError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid scenario JSON."})
            return
        if not isinstance(payload, dict) or payload.keys() not in ({"scenario"}, {"scenario", "window"}):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Select one of the demo scenarios."})
            return
        scenario = payload["scenario"]
        if not isinstance(scenario, str) or scenario not in SCENARIOS:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Select one of the demo scenarios."})
            return
        window = payload.get("window", 1)
        if type(window) is not int or window not in WINDOWS:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Choose a window of 1, 2, 4, or 8 chunks."})
            return
        if not self.server.demo_lock.acquire(blocking=False):
            self.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "A demo is running. Try again in a few seconds."}, 3)
            return
        try:
            if time.monotonic() < self.server.next_run:
                self.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "The demo is ready again in a moment."}, 2)
                return
            try:
                result = self.server.run_demo(scenario, window)
            except (RunnerError, subprocess.SubprocessError, OSError):
                logging.exception("Synthetic transfer failed")
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "The transfer could not finish. Try again."})
            else:
                self.send_json(HTTPStatus.OK, result)
            finally:
                self.server.next_run = time.monotonic() + 2
        finally:
            self.server.demo_lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=os.environ.get("PORT", "10000"))
    parser.add_argument("--bin-dir", type=Path, default=HERE.parent / "build")
    args = parser.parse_args()

    bin_dir = args.bin_dir.resolve()
    script = HERE.parent / "scripts" / "certs.sh"
    if not script.is_file() or any(shutil.which(tool) is None for tool in ("bash", "openssl")):
        parser.error("The demo needs scripts/certs.sh, bash and OpenSSL.")
    for program in ("relay-server", "relay-client"):
        executable = bin_dir / program
        if not executable.is_file() or not os.access(executable, os.X_OK):
            parser.error(f"Build {program} and pass its directory with --bin-dir.")

    stopping = False

    def stop(_number, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logging.basicConfig(level=logging.INFO)
    with DemoServer((args.host, args.port), bin_dir, script) as server:
        logging.info("RelayFlow web demo listening on port %s", server.server_port)
        server.timeout = 0.25
        while not stopping:
            server.handle_request()


if __name__ == "__main__":
    main()
