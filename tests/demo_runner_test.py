"""Local tests for the public demo runner.

Run as python3 tests/demo_runner_test.py build after compiling RelayFlow.
"""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from demo.runner import CHUNK_BYTES, PAYLOAD_BYTES, Runner, RunnerError, SCENARIOS, WINDOWS

BIN_DIR = Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 else ROOT / "build"


class DemoRunnerTests(unittest.TestCase):
    def test_reject_unknown_scenario(self):
        with self.assertRaises(RunnerError):
            Runner(BIN_DIR, BIN_DIR).run("arbitrary-path")
        for value in (True, "4", 3, 9):
            with self.subTest(window=value), self.assertRaises(RunnerError):
                Runner(BIN_DIR, BIN_DIR).run("standard", value)

    def test_all_scenarios(self):
        with tempfile.TemporaryDirectory() as directory:
            certs = Path(directory) / "certs"
            subprocess.run(
                ["bash", str(ROOT / "scripts" / "certs.sh"), str(certs)],
                check=True, capture_output=True, timeout=15,
            )
            runner = Runner(BIN_DIR, certs)
            digests = set()
            for name, window in ((name, window) for name in SCENARIOS for window in WINDOWS):
                with self.subTest(scenario=name, window=window):
                    result = runner.run(name, window)
                    self.assertEqual(result["scenario"], name)
                    self.assertEqual(result["window"], window)
                    self.assertEqual(result["size_bytes"], PAYLOAD_BYTES)
                    self.assertGreater(result["peak_in_flight_chunks"], 0)
                    self.assertLessEqual(result["peak_in_flight_chunks"], window)
                    self.assertGreater(result["peak_in_flight_bytes"], 0)
                    self.assertGreater(result["elapsed_ms"], 0)
                    self.assertIsNotNone(re.fullmatch(r"[a-f0-9]{64}", result["sha256"]))
                    self.assertEqual(result["events"][-1]["stage"], "verified")
                    digests.add(result["sha256"])
                    if name == "restart":
                        self.assertEqual(result["in_flight_at_crash_chunks"], window)
                        self.assertEqual(result["peak_in_flight_chunks"], window)
                        self.assertEqual(result["resubmitted_bytes"], (window - 1) * CHUNK_BYTES)
                        self.assertEqual(result["checkpoint_bytes_before_crash"], CHUNK_BYTES)
                        self.assertEqual(
                            result["sent_bytes"], PAYLOAD_BYTES + result["resubmitted_bytes"],
                        )
                        self.assertEqual(result["verified_before_resume"], CHUNK_BYTES)
                        self.assertEqual(
                            result["verified_before_resume"] + result["sent_after_resume"], PAYLOAD_BYTES,
                        )
                    else:
                        self.assertEqual(result["sent_bytes"], PAYLOAD_BYTES)
                        self.assertIsNone(result["verified_before_resume"])
                        self.assertIsNone(result["sent_after_resume"])
            self.assertEqual(len(digests), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
