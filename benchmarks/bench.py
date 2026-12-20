#!/usr/bin/env python3
"""Measure RelayFlow in isolated local trials. Requires Linux procfs."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform
import random
import resource
import socket
import statistics
import subprocess
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024**2
STRATEGIES = {"fixed64": ["--chunk", "65536"], "fixed256": ["--chunk", "262144"],
              "adaptive": ["--chunk", "65536", "--adaptive"]}
SCENARIOS = {"loopback": [], "delay": ["--delay-ms", "90"],
             "slow_read": ["--read-delay-ms", "10"], "restart": []}


def events(path):
    # A writer may be in the middle of emitting the last line.
    for line in path.read_text().splitlines():
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def wait_for(path, predicate, process, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for item in events(path):
            if predicate(item):
                return item
        if process.poll() is not None:
            break
        time.sleep(0.005)
    raise RuntimeError(f"event not observed in {path.name}: {path.read_text()[-2000:]}")


def rss(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (FileNotFoundError, ProcessLookupError):
        # A child can exit before the status file opens or while procfs reads it.
        pass
    return 0


def cpu():
    total = resource.getrusage(resource.RUSAGE_CHILDREN)
    return total.ru_utime + total.ru_stime


def sha(path):
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for block in iter(lambda: stream.read(MIB), b""):
            hasher.update(block)
        return hasher.hexdigest()


def trial(bins, base, certs, payload, expected, scenario, strategy, run):
    source = base / "input"
    output = base / "output"
    output.mkdir()
    client_log, client_out = base / "client.jsonl", base / "complete.json"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    common = ["--certs", str(certs), "--port", str(port), "--timeout-ms", "10000"]
    processes = []
    peak = 0
    done = threading.Event()

    def sample():
        nonlocal peak
        while not done.is_set():
            peak = max(peak, sum(rss(p.pid) for p in tuple(processes) if p.returncode is None))
            done.wait(0.01)

    def launch(binary, arguments, stdout, stderr):
        with stderr.open("w") as err:
            proc = subprocess.Popen([str(bins / binary), *arguments], stdout=stdout, stderr=err)
        processes.append(proc)
        return proc

    def server(number):
        path = base / f"server-{number}.jsonl"
        proc = launch("relay-server", [*common, "--root", str(output), *SCENARIOS[scenario]],
                      subprocess.DEVNULL, path)
        wait_for(path, lambda e: e.get("event") == "ready", proc)
        return proc

    sampler = threading.Thread(target=sample, daemon=True)
    before_cpu = cpu()
    sampler.start()
    resume = None
    recovery = None
    try:
        current = server(1)
        start = time.monotonic()
        with client_out.open("w") as stream:
            client = launch("relay-client", [*common, "--root", str(source), "--file", payload.name,
                            "--retries", "8", *STRATEGIES[strategy],
                            *(["--pause-ms", "8"] if scenario == "restart" else [])], stream, client_log)
        if scenario == "restart":
            wait_for(client_log, lambda e: e.get("event") == "progress" and
                     e["verified"] >= payload.stat().st_size // 4, client)
            killed_at = time.monotonic()
            current.kill()
            current.wait(timeout=5)
            time.sleep(0.25)
            current = server(2)
            resume = wait_for(client_log, lambda e: e.get("event") == "resume" and e["attempt"] > 0, client)
            recovery = time.monotonic() - killed_at
        if client.wait(timeout=300) != 0:
            raise RuntimeError(client_log.read_text()[-2000:])
        elapsed = time.monotonic() - start
        current.terminate()
        if current.wait(timeout=15) != 0:
            raise RuntimeError("server exit was abnormal")
        cpu_seconds = cpu() - before_cpu
    finally:
        done.set()
        sampler.join()
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    summary = json.loads(client_out.read_text())
    size = payload.stat().st_size
    if sha(output / payload.name) != expected or summary["sha256"] != expected:
        raise RuntimeError("independent output digest mismatch")
    sent_after = None if resume is None else summary["sent"] - resume["sent"]
    if resume is not None and (resume["verified"] <= 0 or sent_after != size - resume["verified"]):
        raise RuntimeError("resume sent data beyond the missing ranges")
    chunk_sizes = sorted({e["chunk"] for e in events(client_log) if e["event"] == "progress"})
    return {
        "scenario": scenario, "strategy": strategy, "trial": run,
        "file_bytes": size, "elapsed_s": round(elapsed, 5),
        "throughput_mib_s": round(size / elapsed / MIB, 4),
        "cpu_s": round(cpu_seconds, 5), "cpu_pct_one_core": round(100 * cpu_seconds / elapsed, 3),
        "rss_peak_sampled_kib": peak, "sent_payload_bytes": summary["sent"],
        "retries": summary["retries"], "chunk_sizes_bytes": chunk_sizes,
        "recovery_s": None if recovery is None else round(recovery, 5),
        "verified_on_resume_bytes": None if resume is None else resume["verified"],
        "sent_after_resume_bytes": sent_after,
        "output_sha256": expected,
    }


def chart(rows):
    medians = {(scenario, strategy): statistics.median(
        r["throughput_mib_s"] for r in rows if r["scenario"] == scenario and r["strategy"] == strategy
    ) for scenario in SCENARIOS for strategy in STRATEGIES}
    # Scale each panel independently so slower cases remain readable.
    colors = ("#0f766e", "#1d4ed8", "#6d28d9")
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" width="850" height="470" viewBox="0 0 850 470">',
             '<rect width="850" height="470" fill="#f8fafc"/>',
             '<g font-family="system-ui,sans-serif" fill="#0f172a">',
             '<text x="24" y="36" font-size="22" font-weight="bold">RelayFlow median throughput</text>',
             '<text x="24" y="62" font-size="14">MiB/s per scenario. Each panel has its own scale.</text>']
    for index, scenario in enumerate(SCENARIOS):
        x, y = 24 + (index % 2) * 412, 88 + (index // 2) * 178
        lines.append(f'<rect x="{x}" y="{y}" width="390" height="158" rx="8" fill="#e2e8f0"/>')
        lines.append(f'<text x="{x+13}" y="{y+24}" font-size="16" font-weight="bold">{scenario}</text>')
        largest = max(medians[scenario, strategy] for strategy in STRATEGIES) or 1
        for j, strategy in enumerate(STRATEGIES):
            dy = y + 41 + j * 33
            value = medians[scenario, strategy]
            lines.append(f'<text x="{x+13}" y="{dy+14}" font-size="13">{strategy}</text>')
            lines.append(f'<rect x="{x+93}" y="{dy}" width="{value/largest*213:.1f}" height="18" '
                         f'rx="3" fill="{colors[j]}"/>')
            lines.append(f'<text x="{x+312}" y="{dy+14}" font-size="13">{value:.2f}</text>')
    return "\n".join([*lines, "</g></svg>", ""])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bin", type=Path, default=Path("build"))
    cli.add_argument("--out", type=Path, default=Path("benchmarks/results"))
    cli.add_argument("--mib", type=int, default=4)
    cli.add_argument("--repeat", type=int, default=2)
    args = cli.parse_args()
    if not 4 <= args.mib <= 32 or not 1 <= args.repeat <= 10:
        cli.error("choose 4–32 MiB and 1–10 repeats")
    rows = []
    with tempfile.TemporaryDirectory(prefix="relay-bench-") as path:
        root = Path(path)
        certs = root / "certs"
        subprocess.run(["bash", str(ROOT / "scripts/certs.sh"), str(certs)], check=True,
                       capture_output=True)
        cases = [(scenario, strategy, i + 1) for i in range(args.repeat)
                 for scenario in SCENARIOS for strategy in STRATEGIES]
        random.Random(17).shuffle(cases)
        block = random.Random(1729).randbytes(MIB)
        for number, (scenario, strategy, run) in enumerate(cases):
            case = root / str(number)
            source = case / "input"
            source.mkdir(parents=True)
            payload = source / "payload.bin"
            with payload.open("wb") as stream:
                for _ in range(args.mib):
                    stream.write(block)
            result = trial(args.bin.resolve(), case, certs, payload, sha(payload), scenario, strategy, run)
            rows.append(result)
            print(f'{scenario:10} {strategy:8} {run} {result["throughput_mib_s"]:8.2f} MiB/s', flush=True)
    rows.sort(key=lambda row: (row["scenario"], row["strategy"], row["trial"]))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "trials.json").write_text(json.dumps({
        "environment": {"kernel": platform.release(), "machine": platform.machine(),
                        "python": platform.python_version(), "os": platform.freedesktop_os_release()["PRETTY_NAME"],
                        "cpu_model": next((line.split(":", 1)[1].strip()
                                           for line in Path("/proc/cpuinfo").read_text().splitlines()
                                           if line.startswith("model name")), "unavailable")},
        "repeats": args.repeat, "file_mib": args.mib, "trials": rows,
    }, indent=2) + "\n")
    with (args.out / "trials.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "throughput.svg").write_text(chart(rows))


if __name__ == "__main__":
    main()
