#!/usr/bin/env python3
"""Measure fixed RelayFlow windows and crash recovery on Linux loopback."""

import argparse
import asyncio
from contextlib import ExitStack, closing, contextmanager
import csv
import json
from pathlib import Path
import platform
import random
import socket
import sqlite3
import statistics
import subprocess
import tempfile
import threading
import time

from bench import MIB, ROOT, cpu, rss, sha, wait_for

HOST = "127.0.0.1"
WINDOWS = (1, 2, 4, 8)
MODES = ("loopback", "delayed_link", "restart")
CHUNK = 64 * 1024
FRAME_TIMEOUT_MS = 10000
CRASH_ACK_HOLD_MS = 4000
DOWNTIME_SECONDS = 0.25
SAMPLE_SECONDS = 0.005


async def delayed_copy(reader, writer, lag):
    """Schedule stream slices FIFO without sleeping in the read path."""
    # At most 2 MiB of slices per direction can wait in this queue.
    queue = asyncio.Queue(maxsize=32)
    loop = asyncio.get_running_loop()

    async def read():
        while True:
            data = await reader.read(CHUNK)
            await queue.put((loop.time() + lag, data))
            if not data:
                return

    async def forward():
        while True:
            due, data = await queue.get()
            await asyncio.sleep(max(0, due - loop.time()))
            if not data:
                writer.write_eof()
                return
            writer.write(data)
            await writer.drain()

    tasks = [asyncio.create_task(work()) for work in (read, forward)]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class DelayedLink:
    """Plain loopback TCP relay. RelayFlow retains end-to-end mutual TLS."""

    def __init__(self, upstream, lag):
        self.upstream = upstream
        self.lag = lag
        self.port = 0
        self.failure = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.handlers = set()

    def __enter__(self):
        self.thread.start()
        if not self.ready.wait(timeout=5):
            raise RuntimeError("Delayed link did not start")
        if self.failure:
            raise RuntimeError("Delayed link could not bind") from self.failure
        return self

    def __exit__(self, *_exc):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise RuntimeError("Delayed link did not stop")
        if self.failure:
            raise RuntimeError("Delayed link failed") from self.failure

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as error:
            self.failure = error
        finally:
            self.ready.set()

    async def _serve(self):
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        async with await asyncio.start_server(self._connect, HOST, 0) as listener:
            self.port = listener.sockets[0].getsockname()[1]
            self.ready.set()
            await self.stop.wait()
        handlers = tuple(self.handlers)
        for task in handlers:
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)

    async def _connect(self, client_reader, client_writer):
        handler = asyncio.current_task()
        self.handlers.add(handler)
        tasks = []
        writers = [client_writer]
        try:
            server_reader, server_writer = await asyncio.open_connection(HOST, self.upstream)
            writers.append(server_writer)
            tasks = [
                asyncio.create_task(delayed_copy(client_reader, server_writer, self.lag)),
                asyncio.create_task(delayed_copy(server_reader, client_writer, self.lag)),
            ]
            await asyncio.gather(*tasks)
        except OSError:
            # Either transfer endpoint may close before the other has drained.
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for writer in writers:
                writer.close()
            await asyncio.gather(*(writer.wait_closed() for writer in writers), return_exceptions=True)
            self.handlers.remove(handler)


def reserve_port():
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        return listener.getsockname()[1]


@contextmanager
def launch(command, stdout, stderr, processes):
    with stdout.open("wb") as out, stderr.open("wb") as error:
        child = subprocess.Popen(command, stdout=out, stderr=error, stdin=subprocess.DEVNULL)
    processes.append(child)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def durable_bytes(target):
    db = target / ".relayflow" / "state.sqlite3"
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as reader:
                count = reader.execute("SELECT coalesce(sum(length), 0) FROM chunks").fetchone()[0]
            if count:
                return count
        except sqlite3.OperationalError:
            # The server may be committing while this read-only observer polls.
            pass
        time.sleep(SAMPLE_SECONDS)
    raise RuntimeError("No durable checkpoint appeared before the planned crash")


def trial(bin_dir, certs, payload, target, expected, mode, window, repeat, delay_ms):
    port = reserve_port()
    output = target / payload.name
    size = payload.stat().st_size
    target.mkdir()
    logs = target.parent / "logs"
    logs.mkdir()
    client_log, client_out = logs / "client.jsonl", logs / "client.out"
    processes = []
    done = threading.Event()
    peak_rss = 0
    sample_error = None

    def sample():
        nonlocal peak_rss, sample_error
        try:
            while not done.is_set():
                rss_now = sum(rss(p.pid) for p in tuple(processes) if p.returncode is None)
                peak_rss = max(peak_rss, rss_now)
                done.wait(SAMPLE_SECONDS)
        except Exception as error:
            sample_error = error

    def common(socket_port):
        return ["--port", str(socket_port), "--certs", str(certs),
                "--timeout-ms", str(FRAME_TIMEOUT_MS)]

    def server(cleanup, label, ack_hold=0):
        log = logs / f"{label}.jsonl"
        command = [str(bin_dir / "relay-server"), *common(port), "--root", str(target),
                   "--workers", "1", "--queue", "2", "--delay-ms", str(ack_hold)]
        proc = cleanup.enter_context(launch(command, logs / f"{label}.out", log, processes))
        wait_for(log, lambda event: event.get("event") == "ready", proc, timeout=5)
        return proc

    before_cpu = cpu()
    sampler = threading.Thread(target=sample)
    sampler.start()
    resume = queued = recovery = committed = None
    try:
        with ExitStack() as cleanup:
            current = server(cleanup, "server-1", CRASH_ACK_HOLD_MS if mode == "restart" else 0)
            client_port = port
            if mode == "delayed_link":
                link = cleanup.enter_context(DelayedLink(port, delay_ms / 1000))
                client_port = link.port
            command = [str(bin_dir / "relay-client"), *common(client_port),
                       "--root", str(payload.parent), "--file", payload.name,
                       "--window", str(window), "--chunk", str(CHUNK), "--retries", "8"]
            started = time.monotonic()
            client = cleanup.enter_context(launch(command, client_out, client_log, processes))

            if mode == "restart":
                queued = wait_for(
                    client_log,
                    lambda e: e.get("event") == "queued" and e.get("attempt") == 0
                    and e.get("in_flight_chunks") == window,
                    client, timeout=5,
                )
                committed = durable_bytes(target)
                if committed != CHUNK or queued["in_flight_bytes"] != window * CHUNK:
                    raise RuntimeError("Crash did not isolate one committed chunk and a full window")
                killed_at = time.monotonic()
                current.kill()
                current.wait(timeout=5)
                if output.exists():
                    raise RuntimeError("A partial transfer was published before restart")
                time.sleep(DOWNTIME_SECONDS)
                current = server(cleanup, "server-2")
                resume = wait_for(
                    client_log,
                    lambda e: e.get("event") == "resume" and e.get("attempt", 0) > 0,
                    client, timeout=10,
                )
                recovery = time.monotonic() - killed_at

            if client.wait(timeout=180) != 0:
                raise RuntimeError(f"Client failed: {client_log.read_text()[-2500:]}")
            elapsed = time.monotonic() - started
            current.terminate()
            if current.wait(timeout=5) != 0:
                raise RuntimeError("Server failed to shut down cleanly")
        cpu_seconds = cpu() - before_cpu
    finally:
        done.set()
        sampler.join()

    if sample_error is not None:
        raise RuntimeError("Memory sampling failed") from sample_error
    if peak_rss == 0:
        raise RuntimeError("No resident memory samples were collected")

    summary = json.loads(client_out.read_text())
    if sha(output) != expected or summary["sha256"] != expected or summary["size"] != size:
        raise RuntimeError("Independent output digest or size did not match")
    if (summary["window"] != window or summary["peak_in_flight_chunks"] != window
            or summary["peak_in_flight_bytes"] != window * CHUNK):
        raise RuntimeError("Reported pipeline peak did not match the tested window")
    sent_after = None
    if resume:
        sent_after = summary["sent"] - resume["sent"]
        if (resume["verified"] != committed or resume["sent"] != queued["sent"]
                or sent_after != size - committed):
            raise RuntimeError("Restart did not skip exactly the durable checkpoint")
    elif summary["sent"] != size or summary["retries"] != 0:
        raise RuntimeError("Uninterrupted trial included unexpected retransmission or retry")

    return {
        "mode": mode, "window": window, "trial": repeat,
        "file_bytes": size, "chunk_bytes": CHUNK,
        "one_way_delay_ms": delay_ms if mode == "delayed_link" else 0,
        "elapsed_s": round(elapsed, 5), "throughput_mib_s": round(size / elapsed / MIB, 4),
        "cpu_s": round(cpu_seconds, 5), "rss_peak_sampled_kib": peak_rss,
        "peak_in_flight_chunks": summary["peak_in_flight_chunks"],
        "peak_in_flight_bytes": summary["peak_in_flight_bytes"],
        "total_submitted_bytes": summary["sent"],
        "queued_chunks_before_crash": queued["in_flight_chunks"] if queued else None,
        "verified_on_resume_bytes": resume["verified"] if resume else None,
        "sent_after_resume_bytes": sent_after,
        "resent_submitted_bytes": resume["sent"] - committed if resume else None,
        "recovery_s": round(recovery, 5) if recovery is not None else None,
        "retries": summary["retries"], "output_sha256": expected,
    }


def report(rows):
    lines = [
        "# RelayFlow window measurements", "",
        "Values are medians of completed trials. Each output passed SHA-256 verification.", "",
        "| Trial mode | Window | Throughput (MiB/s) | CPU (s) | Sampled RSS (MiB) | Recovery (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for mode in MODES:
        for window in WINDOWS:
            selected = [r for r in rows if r["mode"] == mode and r["window"] == window]
            throughput = statistics.median(r["throughput_mib_s"] for r in selected)
            cpu_time = statistics.median(r["cpu_s"] for r in selected)
            memory = statistics.median(r["rss_peak_sampled_kib"] for r in selected) / 1024
            recovery = "—"
            if mode == "restart":
                recovery = f'{1000 * statistics.median(r["recovery_s"] for r in selected):.1f}'
            label = mode.replace("_", " ")
            lines.append(f"| {label} | {window} | {throughput:.2f} | {cpu_time:.3f} | {memory:.2f} | {recovery} |")
    return "\n".join(lines) + "\n"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bin", type=Path, default=Path("build"))
    cli.add_argument("--out", type=Path, default=Path("benchmarks/pipelining-results"))
    cli.add_argument("--mib", type=int, default=4)
    cli.add_argument("--repeat", type=int, default=2)
    cli.add_argument("--delay-ms", type=int, default=20, help="one-way delay for delayed_link trials")
    args = cli.parse_args()
    if not (1 <= args.mib <= 32 and 1 <= args.repeat <= 10 and 1 <= args.delay_ms <= 100):
        cli.error("choose 1–32 MiB, 1–10 repeats and 1–100 ms one-way delay")
    bindir = args.bin.resolve()
    for binary in ("relay-client", "relay-server"):
        if not (bindir / binary).is_file():
            cli.error(f"build {binary} first or supply the output path using --bin")

    rows = []
    with tempfile.TemporaryDirectory(prefix="relayflow-pipeline-bench-") as temp:
        root = Path(temp)
        certs = root / "certs"
        subprocess.run(
            ["bash", str(ROOT / "scripts/certs.sh"), str(certs)],
            capture_output=True, check=True, timeout=12,
        )
        block = random.Random(1729).randbytes(MIB)
        source = root / "input"
        source.mkdir()
        payload = source / "payload.bin"
        with payload.open("wb") as stream:
            for _ in range(args.mib):
                stream.write(block)
        expected = sha(payload)
        cases = [(mode, window, i + 1) for i in range(args.repeat)
                 for mode in MODES for window in WINDOWS]
        random.Random(17).shuffle(cases)
        for number, (mode, window, repeat) in enumerate(cases):
            case = root / str(number)
            case.mkdir()
            row = trial(bindir, certs, payload, case / "receiver", expected,
                        mode, window, repeat, args.delay_ms)
            rows.append(row)
            print(f'{mode:12} window={window} trial={repeat} {row["throughput_mib_s"]:7.2f} MiB/s', flush=True)

    rows.sort(key=lambda row: (MODES.index(row["mode"]), row["window"], row["trial"]))
    environment = {
        "kernel": platform.release(), "machine": platform.machine(),
        "os": platform.freedesktop_os_release().get("PRETTY_NAME"),
        "python": platform.python_version(),
        "cpu_model": next((line.split(":", 1)[1].strip()
                           for line in Path("/proc/cpuinfo").read_text().splitlines()
                           if line.startswith("model name")), "unavailable"),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    metadata = {"environment": environment, "file_mib": args.mib, "chunk_bytes": CHUNK,
                "repeats": args.repeat, "one_way_delay_ms": args.delay_ms,
                "restart_downtime_ms": round(DOWNTIME_SECONDS * 1000), "trials": rows}
    (args.out / "trials.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    with (args.out / "trials.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "summary.md").write_text(report(rows), encoding="utf-8")


if __name__ == "__main__":
    main()
