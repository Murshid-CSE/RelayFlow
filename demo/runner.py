"""Run isolated, fixed-input experiments with the RelayFlow CLI programs."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import socket
import subprocess
import tempfile
import time

SCENARIOS = ("standard", "restart", "adaptive")
PAYLOAD_BYTES = 512 * 1024
PAYLOAD_NAME = "synthetic.bin"
CHUNK_BYTES = 64 * 1024
ACK_DELAY_MS = 95
RUN_TIMEOUT = 12.0


class RunnerError(RuntimeError):
    """The engine could not produce a verified experiment result."""


@dataclass(frozen=True)
class Child:
    process: subprocess.Popen
    stdout: Path
    stderr: Path


@contextmanager
def _child(work: Path, name: str, args: list[str]):
    stdout, stderr = work / (name + ".out"), work / (name + ".log")
    with stdout.open("wb") as out, stderr.open("wb") as log:
        process = subprocess.Popen(args, cwd=work, stdin=subprocess.DEVNULL, stdout=out, stderr=log)
    try:
        yield Child(process, stdout, stderr)
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)


def _records(path: Path) -> list[dict]:
    # The child can be between writes of a JSON log line while still running.
    lines = path.read_bytes().split(b"\n")
    return [json.loads(line) for line in lines[:-1] if line]


def _wait_for(child: Child, event: str, deadline: float) -> dict:
    while time.monotonic() < deadline:
        match = next((row for row in _records(child.stderr) if row.get("event") == event), None)
        if match is not None:
            return match
        if child.process.poll() is not None:
            # Read once more after poll confirms that the child closed its stream.
            for row in _records(child.stderr):
                if row.get("event") == event:
                    return row
            raise RunnerError(f"The engine exited before its {event} event.")
        time.sleep(min(0.02, max(0, deadline - time.monotonic())))
    raise RunnerError(f"The engine timed out waiting for its {event} event.")


def _complete(child: Child, deadline: float) -> dict:
    if child.process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
        raise RunnerError("The client did not complete the transfer.")
    rows = _records(child.stdout)
    if len(rows) != 1 or rows[0].get("event") != "complete":
        raise RunnerError("The client did not report a completion record.")
    return rows[0]


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class Runner:
    """Wrap one loopback server and client pair per synthetic request."""

    def __init__(self, bin_dir: Path, cert_dir: Path):
        self.bin_dir = Path(bin_dir).resolve()
        self.cert_dir = Path(cert_dir).resolve()

    def run(self, scenario: str) -> dict:
        if scenario not in SCENARIOS:
            raise RunnerError("Unknown demo scenario.")
        try:
            with tempfile.TemporaryDirectory(prefix="relayflow-web-") as directory:
                return self._run(Path(directory), scenario)
        except subprocess.TimeoutExpired as error:
            raise RunnerError("The transfer did not finish in time.") from error
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise RunnerError("The engine could not produce a verified result.") from error

    def _args(self, role: str, root: Path, port: int) -> list[str]:
        return [
            str(self.bin_dir / ("relay-" + role)), "--root", str(root),
            "--certs", str(self.cert_dir), "--port", str(port), "--timeout-ms", "2500",
        ]

    def _run(self, work: Path, scenario: str) -> dict:
        source, target = work / "source", work / "target"
        source.mkdir()
        target.mkdir()
        input_path, output_path = source / PAYLOAD_NAME, target / PAYLOAD_NAME
        payload = bytes(range(256)) * (PAYLOAD_BYTES // 256)
        input_path.write_bytes(payload)
        expected = hashlib.sha256(payload).hexdigest()
        port = _port()
        start = time.monotonic()
        deadline = start + RUN_TIMEOUT

        server_args = self._args("server", target, port) + ["--workers", "1", "--queue", "2"]
        client_args = self._args("client", source, port) + [
            "--file", PAYLOAD_NAME, "--retries", "0", "--chunk", str(CHUNK_BYTES),
        ]
        events = [{
            "stage": "setup", "label": "Synthetic file prepared",
            "detail": f"{len(payload):,} bytes in a disposable local workspace.",
        }]

        verified_before_resume = None
        sent_after_resume = None
        if scenario == "restart":
            before = self._interrupt(work, server_args, client_args, output_path, deadline)
            events.append({
                "stage": "checkpoint", "label": "Durable checkpoint acknowledged",
                "detail": f"The client received an ACK for {before['verified']:,} verified bytes.",
            })
            events.append({
                "stage": "interrupted", "label": "Server stopped during transfer",
                "detail": "The server and interrupted client exited. The staging files and SQLite ledger stayed on disk.",
            })

        if scenario == "adaptive":
            server_args += ["--delay-ms", str(ACK_DELAY_MS)]
            client_args += ["--adaptive"]

        with _child(work, "server-final", server_args) as server:
            _wait_for(server, "ready", deadline)
            with _child(work, "client-final", client_args) as client:
                state = _wait_for(client, "resume", deadline)
                report = _complete(client, deadline)
                progress = [row for row in _records(client.stderr) if row["event"] == "progress"]

        if report["size"] != len(payload) or report["id"] != state["id"]:
            raise RunnerError("The result does not match the requested transfer.")
        if output_path.stat().st_size != len(payload):
            raise RunnerError("The published file has an unexpected length.")
        result_hash = hashlib.sha256(output_path.read_bytes()).hexdigest()
        if result_hash != expected or report["sha256"] != expected:
            raise RunnerError("The end-to-end verification did not match.")

        if scenario == "restart":
            verified_before_resume = state["verified"]
            sent_after_resume = report["sent"]
            if (verified_before_resume != before["verified"] or state["id"] != before["id"]
                    or sent_after_resume != len(payload) - verified_before_resume):
                raise RunnerError("The resumed transfer did not skip exactly the committed bytes.")
            sent_bytes = before["sent"] + sent_after_resume
            events.append({
                "stage": "resumed", "label": "Transfer resumed from SQLite",
                "detail": f"The client skipped {verified_before_resume:,} verified bytes and sent {sent_after_resume:,} remaining bytes.",
            })
        else:
            sent_bytes = report["sent"]
            if state["verified"] != 0 or sent_bytes != len(payload):
                raise RunnerError("The new transfer did not send the expected bytes.")
            if scenario == "adaptive":
                sizes = sorted({row["chunk"] for row in progress})
                if not sizes:
                    raise RunnerError("The client did not report chunk sizes.")
                observed = ", ".join(f"{size:,}" for size in sizes)
                events.append({
                    "stage": "adaptive", "label": "Adaptive chunks observed",
                    "detail": f"With a {ACK_DELAY_MS} ms lab ACK delay, the client sent chunks of {observed} bytes.",
                })
            else:
                events.append({
                    "stage": "transfer", "label": "Chunks acknowledged over mutual TLS",
                    "detail": f"The sender received {len(progress)} durable chunk ACKs.",
                })

        events.append({
            "stage": "verified", "label": "Published file verified",
            "detail": "The Python SHA-256 of the destination matched both the input and the C++ client result.",
        })
        return {
            "scenario": scenario, "size_bytes": len(payload),
            "verified_before_resume": verified_before_resume, "sent_after_resume": sent_after_resume,
            "sent_bytes": sent_bytes, "elapsed_ms": round((time.monotonic() - start) * 1000),
            "sha256": result_hash, "events": events,
        }

    @staticmethod
    def _interrupt(work: Path, server_args: list[str], client_args: list[str],
                   output_path: Path, deadline: float) -> dict:
        with _child(work, "server-initial", server_args) as server:
            _wait_for(server, "ready", deadline)
            # Leave plenty of time to observe the first ACK before the next chunk.
            with _child(work, "client-initial", client_args + ["--pause-ms", "5000"]) as client:
                row = _wait_for(client, "progress", deadline)
                if not (0 < row["verified"] < PAYLOAD_BYTES and row["sent"] == row["verified"]):
                    raise RunnerError("The first transfer did not reach a partial checkpoint.")
                server.process.kill()
                client.process.kill()
        if output_path.exists():
            raise RunnerError("The interrupted transfer unexpectedly published a file.")
        return row
