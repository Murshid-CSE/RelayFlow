"""Run isolated, fixed-input experiments with the RelayFlow CLI programs."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time

SCENARIOS = ("standard", "restart", "adaptive")
WINDOWS = (1, 2, 4, 8)
PAYLOAD_BYTES = 512 * 1024
PAYLOAD_NAME = "synthetic.bin"
CHUNK_BYTES = 64 * 1024
ACK_DELAY_MS = 95
CRASH_ACK_DELAY_MS = 5000
RUN_TIMEOUT = 12.0


class RunnerError(RuntimeError):
    """The engine could not produce a verified experiment result."""


@dataclass(frozen=True)
class Child:
    process: subprocess.Popen
    stdout: Path
    stderr: Path


@dataclass(frozen=True)
class CrashSample:
    transfer_id: str
    sent_bytes: int
    in_flight_chunks: int
    in_flight_bytes: int
    checkpoint_bytes: int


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


def _wait_for(child: Child, event: str, deadline: float, predicate=lambda _row: True) -> dict:
    def match():
        return next(
            (row for row in _records(child.stderr) if row.get("event") == event and predicate(row)),
            None,
        )

    while time.monotonic() < deadline:
        record = match()
        if record is not None:
            return record
        if child.process.poll() is not None:
            # Read once more after poll confirms that the child closed its stream.
            record = match()
            if record is not None:
                return record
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


def _wait_for_checkpoint(database: Path, transfer_id: str, deadline: float) -> int:
    # Observe only committed SQLite rows while the server is withholding its first ACK.
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as ledger:
        while time.monotonic() < deadline:
            try:
                saved, = ledger.execute(
                    "SELECT COALESCE(SUM(length), 0) FROM chunks WHERE id = ?",
                    (transfer_id,),
                ).fetchone()
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
            else:
                if saved > 0:
                    return saved
            time.sleep(min(0.02, max(0, deadline - time.monotonic())))
    raise RunnerError("The interrupted transfer did not produce a durable checkpoint.")


class Runner:
    """Wrap one loopback server and client pair per synthetic request."""

    def __init__(self, bin_dir: Path, cert_dir: Path):
        self.bin_dir = Path(bin_dir).resolve()
        self.cert_dir = Path(cert_dir).resolve()

    def run(self, scenario: str, window: int = 1) -> dict:
        if scenario not in SCENARIOS:
            raise RunnerError("Unknown demo scenario.")
        if type(window) is not int or window not in WINDOWS:
            raise RunnerError("Unsupported demo window.")
        try:
            with tempfile.TemporaryDirectory(prefix="relayflow-web-") as directory:
                return self._run(Path(directory), scenario, window)
        except subprocess.TimeoutExpired as error:
            raise RunnerError("The transfer did not finish in time.") from error
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            raise RunnerError("The engine could not produce a verified result.") from error

    def _args(self, role: str, root: Path, port: int) -> list[str]:
        return [
            str(self.bin_dir / ("relay-" + role)), "--root", str(root),
            "--certs", str(self.cert_dir), "--port", str(port), "--timeout-ms", "2500",
        ]

    def _run(self, work: Path, scenario: str, window: int) -> dict:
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
        # Leave data after the initial window so even window 8 can show adaptation.
        chunk = CHUNK_BYTES // 2 if scenario == "adaptive" else CHUNK_BYTES
        client_args = self._args("client", source, port) + [
            "--file", PAYLOAD_NAME, "--retries", "0", "--chunk", str(chunk), "--window", str(window),
        ]
        events = [{
            "stage": "setup", "label": "Synthetic file prepared",
            "detail": f"{len(payload):,} bytes in a disposable local workspace.",
        }]

        verified_before_resume = None
        sent_after_resume = None
        before = None
        if scenario == "restart":
            before = self._interrupt(work, server_args, client_args, output_path, window, deadline)
            events.append({
                "stage": "checkpoint", "label": "Checkpoint committed before the first ACK",
                "detail": f"SQLite reported {before.checkpoint_bytes:,} durable bytes before the server was stopped.",
            })
            events.append({
                "stage": "interrupted", "label": "Server stopped during transfer",
                "detail": f"The client still awaited ACKs for {before.in_flight_chunks} "
                          f"chunks ({before.in_flight_bytes:,} bytes). The staging files and SQLite ledger stayed on disk.",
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

        peak_chunks = report["peak_in_flight_chunks"]
        peak_bytes = report["peak_in_flight_bytes"]
        if (report["window"] != window or not 0 < peak_chunks <= window
                or not 0 < peak_bytes <= len(payload)):
            raise RunnerError("The engine reported an invalid transfer window.")

        if before is not None:
            verified_before_resume = state["verified"]
            sent_after_resume = report["sent"]
            if (state["id"] != before.transfer_id
                    or not before.checkpoint_bytes <= verified_before_resume <= before.sent_bytes
                    or not 0 < verified_before_resume < len(payload)
                    or sent_after_resume != len(payload) - verified_before_resume):
                raise RunnerError("The resumed transfer did not skip exactly the committed bytes.")
            sent_bytes = before.sent_bytes + sent_after_resume
            peak_chunks = max(peak_chunks, before.in_flight_chunks)
            peak_bytes = max(peak_bytes, before.in_flight_bytes)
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
            "window": window, "peak_in_flight_chunks": peak_chunks, "peak_in_flight_bytes": peak_bytes,
            "in_flight_at_crash_chunks": before.in_flight_chunks if before is not None else None,
            "in_flight_at_crash_bytes": before.in_flight_bytes if before is not None else None,
            "checkpoint_bytes_before_crash": before.checkpoint_bytes if before is not None else None,
            "resubmitted_bytes": sent_bytes - len(payload),
            "sha256": result_hash, "events": events,
        }

    @staticmethod
    def _interrupt(work: Path, server_args: list[str], client_args: list[str],
                   output_path: Path, window: int, deadline: float) -> CrashSample:
        # The lab delay is applied after the durable write and before the ACK.
        server_args = server_args + ["--delay-ms", str(CRASH_ACK_DELAY_MS)]
        with _child(work, "server-initial", server_args) as server:
            _wait_for(server, "ready", deadline)
            with _child(work, "client-initial", client_args) as client:
                state = _wait_for(client, "resume", deadline)
                row = _wait_for(
                    client, "queued", deadline,
                    lambda event: event.get("in_flight_chunks") == window,
                )
                if (state["verified"] != 0 or row["verified"] != 0
                        or not 0 < row["sent"] <= PAYLOAD_BYTES or row["sent"] != row["in_flight_bytes"]):
                    raise RunnerError("The first transfer did not fill its initial window.")
                database = output_path.parent / ".relayflow" / "state.sqlite3"
                saved = _wait_for_checkpoint(database, state["id"], deadline)
                server.process.kill()
                client.process.kill()
            if any(record.get("event") == "progress" for record in _records(client.stderr)):
                raise RunnerError("An ACK arrived before the planned interruption.")
        if output_path.exists():
            raise RunnerError("The interrupted transfer unexpectedly published a file.")
        return CrashSample(state["id"], row["sent"], row["in_flight_chunks"], row["in_flight_bytes"], saved)
