"""Drive actual loopback TCP/TLS and independently construct v1 wire fixtures."""
import concurrent.futures
from contextlib import closing
import hashlib
import json
from pathlib import Path
import select
import socket
import ssl
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.argv.pop(1)).resolve()
HEADER = struct.Struct("!4sBBHI")
RANGE = struct.Struct("!QI")
BLOCK = 16384
MIB = 1024 * 1024
FLIGHT_CAP = 4 * MIB


def frame(kind, data=b""):
    return HEADER.pack(b"RLF1", 1, kind, 0, len(data)) + data


def read_exact(peer, size):
    parts = bytearray()
    while len(parts) < size:
        part = peer.recv(size - len(parts))
        if not part:
            raise EOFError("incomplete TLS message")
        parts.extend(part)
    return bytes(parts)


def receive(peer):
    magic, version, kind, reserved, size = HEADER.unpack(read_exact(peer, HEADER.size))
    assert (magic, version, reserved) == (b"RLF1", 1, 0)
    assert size < 7 * 1024**2
    return kind, read_exact(peer, size)


def begin(name, data):
    return struct.pack("!Q", len(data)) + hashlib.sha256(data).digest() + name.encode()


def chunk(offset, data):
    return struct.pack("!Q", offset) + hashlib.sha256(data).digest() + data


def read_events(path):
    # The writer may still be emitting its last JSON record.
    complete_lines = path.read_bytes().split(b"\n")[:-1]
    return [json.loads(line) for line in complete_lines if line.startswith(b"{")]


class RelayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.TemporaryDirectory(prefix="relay-tests-")
        cls.addClassCleanup(cls.base.cleanup)
        cls.certs = Path(cls.base.name) / "certs"
        subprocess.run(["bash", str(ROOT / "scripts/certs.sh"), str(cls.certs)],
                       check=True, capture_output=True)

    def setUp(self):
        self.local = tempfile.TemporaryDirectory(dir=self.base.name)
        self.addCleanup(self.local.cleanup)
        self.folder = Path(self.local.name)
        self.source, self.output = self.folder / "in", self.folder / "out"
        self.source.mkdir()
        self.output.mkdir()
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            self.port = port.getsockname()[1]
        self.server = None
        self.addCleanup(self.stop)

    def start(self, *extra, certs=None):
        self.server = subprocess.Popen(
            [str(BIN / "relay-server"), "--root", str(self.output),
             "--certs", str(certs or self.certs), "--port", str(self.port), *extra],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        line = self.server.stderr.readline()
        self.assertEqual(json.loads(line)["event"], "ready", line)

    def stop(self, crash=False):
        if self.server is not None:
            server, self.server = self.server, None
            if server.poll() is None:
                server.kill() if crash else server.terminate()
            _, errors = server.communicate(timeout=15)
            if not crash:
                self.assertEqual(server.returncode, 0, errors)
                self.assertNotIn("Sanitizer", errors)

    def peer(self, authenticated=True):
        context = ssl.create_default_context(cafile=str(self.certs / "ca.crt"))
        if authenticated:
            context.load_cert_chain(self.certs / "client.crt", self.certs / "client.key")
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=4)
        try:
            return context.wrap_socket(connection, server_hostname="localhost")
        except Exception:
            connection.close()
            raise

    def client_command(self, name, *extra):
        return [str(BIN / "relay-client"), "--root", str(self.source), "--certs", str(self.certs),
                "--port", str(self.port), "--file", name, *extra]

    def client(self, name, *extra, ok=True):
        done = subprocess.run(
            self.client_command(name, *extra),
            text=True, capture_output=True, timeout=30,
        )
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn('"event":"failure"', done.stderr)
        self.assertNotIn("Sanitizer", done.stderr)
        return done

    def test_concurrent_binary_empty_and_repeat(self):
        self.start()
        names = {"zero.dat": b"", "tail.dat": bytes(range(256)) * 2000 + b"\x00\xff\x01",
                 "random.bin": b"hello" * 14000}
        for name, data in names.items():
            (self.source / name).write_bytes(data)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            summaries = list(pool.map(self.client, names))
        for (name, data), summary in zip(names.items(), summaries):
            self.assertEqual(summary["sent"], len(data))
            self.assertEqual((self.output / name).read_bytes(), data)
            self.assertEqual(self.client(name)["sent"], 0)

    def test_fragmented_out_of_order_and_duplicates(self):
        self.start()
        data = b"A" * BLOCK + b"\x00\x01"
        meta = begin("ranges.bin", data)
        with self.peer() as peer:
            for byte in frame(1, meta):
                peer.sendall(bytes([byte]))
            self.assertEqual(receive(peer), (2, hashlib.sha256(meta).digest()))
            for offset, piece in [(BLOCK, data[BLOCK:]), (BLOCK, data[BLOCK:]), (0, data[:BLOCK])]:
                peer.sendall(frame(3, chunk(offset, piece)))
                self.assertEqual(receive(peer), (4, RANGE.pack(offset, len(piece))))
            peer.sendall(frame(5))
            self.assertEqual(receive(peer), (6, hashlib.sha256(data).digest()))
        self.assertEqual((self.output / "ranges.bin").read_bytes(), data)

    def test_disconnect_mid_frame_and_server_restart(self):
        self.start()
        data = b"\x01" * BLOCK + b"\x02" * (BLOCK + 19)
        name = "resumed.dat"
        (self.source / name).write_bytes(data)
        with self.peer() as peer:
            peer.sendall(frame(1, begin(name, data)))
            self.assertEqual(receive(peer)[0], 2)
            peer.sendall(frame(3, chunk(0, data[:BLOCK])))
            self.assertEqual(receive(peer)[0], 4)
            peer.sendall(frame(3, chunk(BLOCK, data[BLOCK:2*BLOCK]))[:128])
        self.stop(crash=True)
        self.assertFalse((self.output / name).exists())
        self.start()
        self.assertEqual(self.client(name, "--chunk", "32768")["sent"], len(data) - BLOCK)
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_commit_before_lost_ack(self):
        self.start("--delay-ms", "3000")
        data = b"C" * BLOCK + b"D"
        name = "lost-ack"
        (self.source / name).write_bytes(data)
        with self.peer() as peer:
            peer.sendall(frame(1, begin(name, data)))
            self.assertEqual(receive(peer)[0], 2)
            peer.sendall(frame(3, chunk(0, data[:BLOCK])))
            limit = time.monotonic() + 2
            with sqlite3.connect(self.output / ".relayflow" / "state.sqlite3") as db:
                while db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0:
                    self.assertLess(time.monotonic(), limit)
                    time.sleep(0.01)
            self.stop(crash=True)
        self.start()
        self.assertEqual(self.client(name)["sent"], 1)
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_pipeline_recovers_in_same_process_after_lost_ack(self):
        self.start("--delay-ms", "5000")
        name = "pipeline-crash.bin"
        data = bytes(range(256)) * (BLOCK // 256 * 16) + b"\x00\xff\x03"
        (self.source / name).write_bytes(data)
        trace = self.folder / "client.jsonl"
        database = self.output / ".relayflow" / "state.sqlite3"
        with trace.open("wb") as log:
            client = subprocess.Popen(
                self.client_command(name, "--chunk", str(BLOCK), "--window", "4", "--retries", "8"),
                stdout=subprocess.PIPE, stderr=log, text=True,
            )
        try:
            deadline = time.monotonic() + 8
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
                while time.monotonic() < deadline and client.poll() is None:
                    events = read_events(trace)
                    first_window = next((
                        event for event in events
                        if event["event"] == "queued" and event["attempt"] == 0
                        and event["in_flight_chunks"] == 4
                    ), None)
                    durable = db.execute("SELECT coalesce(sum(length), 0) FROM chunks").fetchone()[0]
                    if first_window is not None and durable > 0:
                        self.assertEqual(first_window["in_flight_bytes"], 4 * BLOCK)
                        self.assertEqual(first_window["verified"], 0)
                        self.assertLess(durable, first_window["sent"])
                        break
                    time.sleep(0.01)
                else:
                    self.fail(f"Did not observe queued and durable data together:\n{trace.read_text()}")
            self.stop(crash=True)
            self.assertFalse((self.output / name).exists())
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
                kept = db.execute("SELECT coalesce(sum(length), 0) FROM chunks").fetchone()[0]
            self.assertGreaterEqual(kept, durable)
            self.assertLess(kept, first_window["sent"])

            self.start()
            stdout, _ = client.communicate(timeout=20)
            self.assertEqual(client.returncode, 0, trace.read_text())
        finally:
            if client.poll() is None:
                client.kill()
                client.communicate(timeout=4)

        events = read_events(trace)
        self.assertFalse(any(event["event"] == "progress" and event["attempt"] == 0 for event in events),
                         "The original server must stop before the client sees a durable ACK")
        restored = next(event for event in events if event["event"] == "resume" and event["attempt"] > 0)
        summary = json.loads(stdout)
        self.assertEqual(restored["verified"], kept)
        self.assertEqual(restored["id"], summary["id"])
        self.assertEqual(summary["sent"] - restored["sent"], len(data) - kept)
        self.assertEqual(summary["peak_in_flight_chunks"], 4)
        self.assertEqual(summary["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_pipeline_byte_cap_with_slow_tls_reader(self):
        self.start("--read-delay-ms", "1")
        name = "flight-bytes.bin"
        data = bytes(range(256)) * (5 * MIB // 256) + b"tail"
        (self.source / name).write_bytes(data)
        done = subprocess.run(
            self.client_command(name, "--window", "8", "--chunk", str(MIB)),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        summary = json.loads(done.stdout)
        events = [json.loads(line) for line in done.stderr.splitlines()]
        queued = [event for event in events if event["event"] == "queued"]
        self.assertTrue(queued)
        self.assertEqual(max(event["in_flight_bytes"] for event in queued), FLIGHT_CAP)
        self.assertEqual(max(event["in_flight_chunks"] for event in queued), 4)
        self.assertTrue(all(0 < event["in_flight_bytes"] <= FLIGHT_CAP for event in queued))
        self.assertEqual(summary["window"], 8)
        self.assertEqual(summary["peak_in_flight_bytes"], FLIGHT_CAP)
        self.assertEqual(summary["peak_in_flight_chunks"], 4)
        self.assertEqual(summary["sent"], len(data))
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_pipeline_count_cap_on_sparse_resume(self):
        self.start()
        name = "flight-gaps.bin"
        data = bytes(range(256)) * (9 * BLOCK // 256) + b"\xfe\x00\x01"
        (self.source / name).write_bytes(data)
        with self.peer() as peer:
            peer.sendall(frame(1, begin(name, data)))
            self.assertEqual(receive(peer)[0], 2)
            for offset in (4 * BLOCK, BLOCK):
                peer.sendall(frame(3, chunk(offset, data[offset:offset + BLOCK])))
                self.assertEqual(receive(peer), (4, RANGE.pack(offset, BLOCK)))
        summary = self.client(name, "--window", "2", "--chunk", str(BLOCK))
        self.assertEqual(summary["window"], 2)
        self.assertEqual(summary["peak_in_flight_chunks"], 2)
        self.assertEqual(summary["peak_in_flight_bytes"], 2 * BLOCK)
        self.assertEqual(summary["sent"], len(data) - 2 * BLOCK)
        self.assertEqual(summary["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_pipeline_empty_input_and_invalid_window(self):
        self.start()
        name = "pipeline-empty.bin"
        (self.source / name).write_bytes(b"")
        for window in ("0", "9"):
            with self.subTest(window=window):
                self.client(name, "--window", window, ok=False)
        self.assertFalse((self.output / name).exists())
        summary = self.client(name, "--window", "8")
        self.assertEqual(summary["window"], 8)
        self.assertEqual(summary["peak_in_flight_chunks"], 0)
        self.assertEqual(summary["peak_in_flight_bytes"], 0)
        self.assertEqual(summary["sent"], 0)
        self.assertEqual((self.output / name).read_bytes(), b"")

    def test_pipeline_rejects_ack_for_wrong_pending_range(self):
        name = "wrong-ack.bin"
        data = b"A" * BLOCK + b"B" * BLOCK
        (self.source / name).write_bytes(data)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.certs / "server.crt", self.certs / "server.key")
        context.load_verify_locations(cafile=str(self.certs / "ca.crt"))
        context.verify_mode = ssl.CERT_REQUIRED
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.port))
            listener.listen()
            listener.settimeout(5)
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                result = executor.submit(
                    self.client, name, "--window", "2", "--chunk", str(BLOCK),
                    "--retries", "0", ok=False
                )
                sock, _ = listener.accept()
                with sock:
                    sock.settimeout(5)
                    with context.wrap_socket(sock, server_side=True) as peer:
                        meta = begin(name, data)
                        self.assertEqual(receive(peer), (1, meta))
                        peer.sendall(frame(2, hashlib.sha256(meta).digest()))
                        self.assertEqual(receive(peer), (3, chunk(0, data[:BLOCK])))
                        self.assertEqual(receive(peer), (3, chunk(BLOCK, data[BLOCK:])))
                        # The second chunk is outstanding, but its ACK cannot
                        # retire the head. This deliberately violates v1 order.
                        peer.sendall(frame(4, RANGE.pack(BLOCK, BLOCK)))
                        self.assertEqual(peer.recv(1), b"")
                failure = result.result(timeout=10)
                self.assertIn("ACK identifies a different range", failure.stderr)
                self.assertEqual(failure.stdout, "")

    def test_client_death_and_same_transfer_admission(self):
        self.start()
        name = "client-restart.bin"
        data = b"\x00\xff" * (BLOCK * 12)
        (self.source / name).write_bytes(data)
        command = self.client_command(name, "--pause-ms", "5000", "--timeout-ms", "3000", "--retries", "0")
        proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            events = map(json.loads, proc.stderr)
            first = next(events, {})
            self.assertEqual(first.get("event"), "resume", first)
            progress = next((event for event in events if event["event"] == "progress"), None)
            self.assertIsNotNone(progress, "Client exited before its first durable ACK")
            self.assertIn("active session", self.client(name, "--retries", "0", ok=False).stderr)
            self.assertFalse((self.output / name).exists())
        finally:
            proc.kill()
            proc.communicate(timeout=4)
        summary = self.client(name)
        self.assertEqual(summary["sent"], len(data) - progress["verified"])
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_invalid_input_and_authentication(self):
        self.start()
        (self.source / "link").symlink_to(self.folder / "other-file")
        self.client("../other-file", ok=False)
        self.client("link", ok=False)
        with self.assertRaises((OSError, EOFError)):
            with self.peer(authenticated=False) as peer:
                peer.sendall(frame(1, begin("unauthorized", b"")))
                receive(peer)
        with self.peer() as peer:
            peer.sendall(frame(1, begin("bad", b"a")))
            self.assertEqual(receive(peer)[0], 2)
            peer.sendall(frame(3, struct.pack("!Q", 0) + bytes(32) + b"a"))
            kind, detail = receive(peer)
            self.assertEqual(kind, 7)
            self.assertIn(b"hash", detail)
        with self.peer() as peer:
            peer.sendall(frame(1, begin("incomplete", b"a")))
            self.assertEqual(receive(peer)[0], 2)
            peer.sendall(frame(5))
            self.assertEqual(receive(peer)[0], 7)
        with self.peer() as peer:
            peer.sendall(HEADER.pack(b"RLF1", 1, 1, 0, 1 << 30))
            self.assertEqual(receive(peer)[0], 7)
        self.assertEqual(list(self.output.iterdir()), [self.output / ".relayflow"])

    def test_bounded_queue_timeout_and_graceful_shutdown(self):
        self.start("--workers", "1", "--queue", "1", "--timeout-ms", "1400")
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as first:
            with socket.create_connection(("127.0.0.1", self.port), timeout=2):
                with socket.create_connection(("127.0.0.1", self.port), timeout=2) as extra:
                    self.assertEqual(extra.recv(1), b"")
                self.assertEqual(first.recv(1), b"")
                started = time.monotonic()
                self.stop()
                self.assertLess(time.monotonic() - started, 1.2)

    def test_whole_file_mismatch_can_be_retried_after_restart(self):
        self.start()
        name = "whole-file.bin"
        data = b"\x10" * BLOCK + b"\x20"
        (self.source / name).write_bytes(data)
        with self.peer() as peer:
            peer.sendall(frame(1, begin(name, data)))
            self.assertEqual(receive(peer)[0], 2)
            # Both DATA digests are valid, but together the bytes disagree with BEGIN.
            peer.sendall(frame(3, chunk(0, data[:BLOCK])))
            self.assertEqual(receive(peer)[0], 4)
            peer.sendall(frame(3, chunk(BLOCK, b"\x21")))
            self.assertEqual(receive(peer)[0], 4)
            peer.sendall(frame(5))
            kind, detail = receive(peer)
            self.assertEqual(kind, 7)
            self.assertIn(b"Checkpoints cleared", detail)
        self.assertFalse((self.output / name).exists())
        self.stop()
        self.start()
        self.assertEqual(self.client(name)["sent"], len(data))
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_partial_frame_uses_one_deadline(self):
        self.start("--workers", "1", "--timeout-ms", "600")
        name = "deadline.bin"
        data = b"deadline"
        (self.source / name).write_bytes(data)
        with self.peer() as peer:
            wire = frame(1, begin(name, data))
            # The first 12 bytes complete the header well before the common
            # deadline. The body keeps arriving past that same deadline.
            for byte in wire[:24]:
                peer.sendall(bytes([byte]))
                readable, _, _ = select.select([peer], [], [], 0.035)
                if readable:
                    self.assertEqual(peer.recv(1), b"")
                    break
            else:
                self.fail("continuous partial progress extended the frame deadline")
        self.assertEqual(self.client(name)["sent"], len(data))

    def test_maximum_chunk_with_slow_tls_reader(self):
        self.start("--read-delay-ms", "3")
        name = "max-chunk.bin"
        data = bytes(range(256)) * 4096 + b"\x00\xff"
        (self.source / name).write_bytes(data)
        self.assertEqual(self.client(name, "--chunk", "1048576")["sent"], len(data))
        self.assertEqual((self.output / name).read_bytes(), data)

    def test_cpp_client_rejects_server_from_unrelated_ca(self):
        other_certs = self.folder / "other-ca"
        subprocess.run(["bash", str(ROOT / "scripts/certs.sh"), str(other_certs)],
                       check=True, capture_output=True, timeout=10)
        self.start(certs=other_certs)
        name = "untrusted.bin"
        (self.source / name).write_bytes(b"local test")
        failure = self.client(name, "--retries", "0", ok=False)
        self.assertIn("TLS", failure.stderr)
        self.assertFalse((self.output / name).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
