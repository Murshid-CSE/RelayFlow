"""Capture the same twelve verified runs as the interactive lab, without a network."""

import json
from pathlib import Path
import subprocess
import tempfile

from runner import Runner, SCENARIOS, WINDOWS


def capture():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as temp:
        certs = Path(temp) / "certs"
        subprocess.run(
            ["bash", str(root / "scripts/certs.sh"), str(certs)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        runner = Runner(root / "bin", certs)
        return {
            scenario: {window: runner.run(scenario, window) for window in WINDOWS}
            for scenario in SCENARIOS
        }


if __name__ == "__main__":
    print(json.dumps(capture(), indent=2))
