"""Exercise the web bridge and real engine inside a local Linux container."""

from http import HTTPStatus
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
        for asset in ("/style.css", "/app.js"):
            with urlopen(self.base + asset, timeout=5) as response:
                self.assertTrue(response.read())
        with self.assertRaises(HTTPError) as missing:
            urlopen(self.base + "/demo/server.py", timeout=5)
        self.assertEqual(missing.exception.code, HTTPStatus.NOT_FOUND)
        for value in ({"scenario": "unknown"}, {"scenario": []},
                      {"scenario": "restart", "size": 100}, {"scenario": "x" * 200}):
            with self.assertRaises(HTTPError) as invalid:
                self.post(value)
            self.assertEqual(invalid.exception.code, HTTPStatus.BAD_REQUEST)
            invalid.exception.close()
        with self.assertRaises(HTTPError) as cross_site:
            self.post({"scenario": "restart"}, **{"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(cross_site.exception.code, HTTPStatus.FORBIDDEN)

    def test_three_real_transfers(self):
        for i, scenario in enumerate(("standard", "restart", "adaptive")):
            if i:
                time.sleep(2.1)
            with self.subTest(scenario=scenario):
                result = self.post({"scenario": scenario})
                self.assertEqual(result["scenario"], scenario)
                self.assertGreater(result["size_bytes"], 0)
                self.assertLessEqual(result["size_bytes"], 1024 * 1024)
                self.assertGreater(result["elapsed_ms"], 0)
                self.assertRegex(result["sha256"], re.compile(r"^[0-9a-f]{64}$"))
                self.assertTrue(result["events"])
                if scenario == "restart":
                    self.assertGreater(result["verified_before_resume"], 0)
                    self.assertGreater(result["sent_after_resume"], 0)
                    self.assertEqual(
                        result["verified_before_resume"] + result["sent_after_resume"],
                        result["size_bytes"],
                    )
                else:
                    self.assertEqual(result["sent_bytes"], result["size_bytes"])
                    self.assertIsNone(result["verified_before_resume"])
                    self.assertIsNone(result["sent_after_resume"])
        with self.assertRaises(HTTPError) as limited:
            self.post({"scenario": "standard"})
        self.assertEqual(limited.exception.code, HTTPStatus.TOO_MANY_REQUESTS)
        self.assertEqual(limited.exception.headers["Retry-After"], "2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
