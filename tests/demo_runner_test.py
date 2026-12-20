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
from demo.runner import PAYLOAD_BYTES, Runner, RunnerError, SCENARIOS

BIN_DIR = Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 else ROOT / "build"


class DemoRunnerTests(unittest.TestCase):
    def test_reject_unknown_scenario(self):
        with self.assertRaises(RunnerError):
            Runner(BIN_DIR, BIN_DIR).run("arbitrary-path")

    def test_all_scenarios(self):
        with tempfile.TemporaryDirectory() as directory:
            certs = Path(directory) / "certs"
            subprocess.run(
                ["bash", str(ROOT / "scripts" / "certs.sh"), str(certs)],
                check=True, capture_output=True, timeout=15,
            )
            runner = Runner(BIN_DIR, certs)
            digests = set()
            for name in SCENARIOS:
                with self.subTest(scenario=name):
                    result = runner.run(name)
                    self.assertEqual(result["scenario"], name)
                    self.assertEqual(result["size_bytes"], PAYLOAD_BYTES)
                    self.assertEqual(result["sent_bytes"], PAYLOAD_BYTES)
                    self.assertGreater(result["elapsed_ms"], 0)
                    self.assertIsNotNone(re.fullmatch(r"[a-f0-9]{64}", result["sha256"]))
                    self.assertEqual(result["events"][-1]["stage"], "verified")
                    digests.add(result["sha256"])
                    if name == "restart":
                        self.assertGreater(result["verified_before_resume"], 0)
                        self.assertEqual(
                            result["verified_before_resume"] + result["sent_after_resume"], PAYLOAD_BYTES,
                        )
                    else:
                        self.assertIsNone(result["verified_before_resume"])
                        self.assertIsNone(result["sent_after_resume"])
            self.assertEqual(len(digests), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
