"""Exercise the web bridge and real engine inside a local Linux container."""

from http import HTTPStatus
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


HERE = Path(__file__).resolve().parent


class LiveDemoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as pick_port:
            pick_port.bind(("127.0.0.1", 0))
            port = pick_port.getsockname()[1]
        cls.base = f"http://127.0.0.1:{port}"
        cls.process = subprocess.Popen(
            [
                sys.executable, "-B", str(HERE / "server.py"), "--port", str(port),
                "--bin-dir", str(HERE.parent / "bin"),
            ],
        )
        cls.addClassCleanup(cls.stop_server)
        end = time.monotonic() + 10
        while time.monotonic() < end and cls.process.poll() is None:
            try:
                with urlopen(cls.base + "/healthz", timeout=1) as response:
                    if json.load(response) == {"status": "ok"}:
                        return
            except (OSError, URLError):
                time.sleep(0.05)
        raise RuntimeError("Demo server did not start.")

    @classmethod
    def stop_server(cls):
        if cls.process.poll() is None:
            cls.process.terminate()
            try:
                cls.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.process.kill()
                cls.process.wait(timeout=5)
        if cls.process.returncode != 0:
            raise RuntimeError(f"Demo server shut down with exit status {cls.process.returncode}.")

    def post(self, value, **headers):
        request = Request(
            self.base + "/api/run",
            json.dumps(value).encode(),
            {"Content-Type": "application/json", **headers},
        )
        with urlopen(request, timeout=25) as response:
            return json.load(response)

    def test_public_routes_and_input_limits(self):
        with urlopen(self.base + "/", timeout=5) as page:
            self.assertIn(b"RelayFlow", page.read())
            self.assertIn("frame-ancestors", page.headers["Content-Security-Policy"])
        # Recruiter links commonly include campaign or referral query parameters.
        with urlopen(self.base + "/?utm_source=portfolio", timeout=5) as page:
            self.assertIn(b"RelayFlow", page.read())
        for asset in ("/style.css", "/app.js", "/engine.js", "/recordings.json"):
            with urlopen(self.base + asset, timeout=5) as response:
                self.assertTrue(response.read())
        with self.assertRaises(HTTPError) as missing:
            urlopen(self.base + "/demo/server.py", timeout=5)
        self.assertEqual(missing.exception.code, HTTPStatus.NOT_FOUND)
        for value in (
            {"scenario": "unknown"}, {"scenario": []}, {"window": 4},
            {"scenario": "restart", "size": 100}, {"scenario": "x" * 200},
            {"scenario": "restart", "window": 3}, {"scenario": "restart", "window": True},
            {"scenario": "restart", "window": 4.0}, {"scenario": "restart", "window": "4"},
        ):
            with self.assertRaises(HTTPError) as invalid:
                self.post(value)
            self.assertEqual(invalid.exception.code, HTTPStatus.BAD_REQUEST)
            invalid.exception.close()
        with self.assertRaises(HTTPError) as cross_site:
            self.post({"scenario": "restart"}, **{"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(cross_site.exception.code, HTTPStatus.FORBIDDEN)

    def test_static_ui_origin(self):
        origin = "https://relayflow-lab.onrender.com"
        headers = {"Origin": origin, "Access-Control-Request-Method": "POST",
                   "Access-Control-Request-Headers": "content-type"}
        preflight = Request(self.base + "/api/run", headers=headers, method="OPTIONS")
        with urlopen(preflight, timeout=5) as response:
            self.assertEqual(response.status, 204)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], origin)
            self.assertIsNone(response.headers["Access-Control-Allow-Credentials"])
        with urlopen(Request(self.base + "/healthz", headers={"Origin": origin}), timeout=5) as r:
            self.assertEqual(r.headers["Access-Control-Allow-Origin"], origin)
        for bad in ({"Origin": origin + ".invalid"}, {"Access-Control-Request-Method": "DELETE"},
                    {"Access-Control-Request-Headers": "authorization"}):
            req = Request(self.base + "/api/run", headers={**headers, **bad}, method="OPTIONS")
            with self.assertRaises(HTTPError) as blocked:
                urlopen(req, timeout=5)
            self.assertEqual(blocked.exception.code, 403)
            blocked.exception.close()
        with self.assertRaises(HTTPError) as problem:
            self.post({"scenario": "bad"}, Origin=origin, **{"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(problem.exception.code, 400)
        self.assertEqual(problem.exception.headers["Access-Control-Allow-Origin"], origin)
        problem.exception.close()

    def test_truncated_request_rejected(self):
        body = b'{"scenario":"standard"}'
        address = self.base.split(":")[-1]
        with socket.create_connection(("127.0.0.1", int(address)), timeout=8) as peer:
            request = (
                b"POST /api/run HTTP/1.1\r\nHost: localhost\r\n"
                b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body) + 1}\r\n\r\n".encode()
                + body
            )
            peer.sendall(request)
            peer.shutdown(socket.SHUT_WR)
            with peer.makefile("rb") as reply:
                self.assertIn(b"400", reply.readline())

    def test_three_real_transfers(self):
        scenarios = (("standard", 1), ("restart", 4), ("adaptive", 8))
        for i, (scenario, window) in enumerate(scenarios):
            if i:
                time.sleep(2.1)
            with self.subTest(scenario=scenario):
                payload = {"scenario": scenario}
                if window != 1:
                    payload["window"] = window
                result = self.post(payload, Origin="https://relayflow-lab.onrender.com", **{"Sec-Fetch-Site": "cross-site"})
                self.assertEqual(result["scenario"], scenario)
                self.assertEqual(result["window"], window)
                self.assertGreater(result["size_bytes"], 0)
                self.assertLessEqual(result["size_bytes"], 1024 * 1024)
                self.assertGreater(result["peak_in_flight_chunks"], 0)
                self.assertLessEqual(result["peak_in_flight_chunks"], window)
                self.assertGreater(result["peak_in_flight_bytes"], 0)
                self.assertGreater(result["elapsed_ms"], 0)
                self.assertRegex(result["sha256"], re.compile(r"^[0-9a-f]{64}$"))
                expected = hashlib.sha256(bytes(range(256)) * 2048).hexdigest()
                self.assertEqual(result["sha256"], expected)
                self.assertTrue(result["events"])
                if scenario == "restart":
                    self.assertEqual(result["in_flight_at_crash_chunks"], 4)
                    self.assertGreater(result["checkpoint_bytes_before_crash"], 0)
                    self.assertGreater(result["resubmitted_bytes"], 0)
                    self.assertGreater(result["verified_before_resume"], 0)
                    self.assertGreater(result["sent_after_resume"], 0)
                    self.assertEqual(
                        result["verified_before_resume"] + result["sent_after_resume"],
                        result["size_bytes"],
                    )
                    self.assertEqual(
                        result["sent_bytes"], result["size_bytes"] + result["resubmitted_bytes"],
                    )
                else:
                    self.assertEqual(result["sent_bytes"], result["size_bytes"])
                    self.assertEqual(result["resubmitted_bytes"], 0)
                    self.assertIsNone(result["verified_before_resume"])
                    self.assertIsNone(result["sent_after_resume"])
        with self.assertRaises(HTTPError) as limited:
            self.post({"scenario": "standard"})
        self.assertEqual(limited.exception.code, HTTPStatus.TOO_MANY_REQUESTS)
        self.assertEqual(limited.exception.headers["Retry-After"], "2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
