# RelayFlow

**[Open the transfer lab](https://relayflow-lab.onrender.com/)** · [Restart simulation](https://murshid-cse.github.io/Murshid-Portfolio/#work/relayflow) · [Benchmark trials](benchmarks/pipelining-results/trials.csv)

Choose a scenario and window size to see a recorded C++ transfer immediately. Select **Run live transfer** for a fresh measurement. After inactivity the engine can take a minute or longer to start. The lab retries for up to two minutes and keeps the recording visible while you wait.

**What survived a crash?** In [eight recorded Linux loopback trials](benchmarks/PIPELINING.md), the receiver kept the first 64 KiB of a 4 MiB file. On restart the client sent the remaining 4,128,768 bytes. All eight files matched the original SHA-256 digest.

[Browser demo guide](docs/WEB-DEMO.md) · [Build and test results](https://github.com/Murshid-CSE/RelayFlow/actions/workflows/ci.yml)

RelayFlow is a C++17 Linux CLI that uploads binary files over TCP and mutual TLS. It keeps verified checkpoints on the receiver. If a connection or process dies mid-upload, start the same transfer again and send only the missing byte ranges.

```mermaid
flowchart LR
    Input[Input directory] --> Client[relay-client]
    Client <-->|Framed messages over TLS 1.3| Listener[Loopback listener]
    Listener --> Queue[Bounded socket queue]
    Queue --> Workers[Worker threads]
    Workers --> Store[Checkpoint store]
    Store --> DB[(SQLite WAL)]
    Store --> Disk[Staging and published files]
```

## Try it

On Ubuntu 24.04 or Ubuntu WSL2, extract the project into your Linux home directory.

```bash
sudo apt-get update
sudo apt-get install -y build-essential cmake ninja-build libssl-dev openssl libsqlite3-dev sqlite3 libgtest-dev python3 gdb
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build --parallel 4
ctest --test-dir build --output-on-failure
bash scripts/demo.sh build
```

The demo starts both programs, kills the server after a durable ACK, then restarts and resumes the upload. It compares the files byte for byte and prints both SHA-256 digests. All traffic stays on loopback.

Docker Desktop or Docker Engine can run the same demonstration. The demo image runs as a non-root user.

```bash
docker build --target test -t relayflow-test .
docker build -t relayflow .
docker run --rm --network none relayflow
```

## What it demonstrates

- Exact reads and writes over a byte stream, with frame bounds and a deadline across partial operations.
- Checkpoint recovery across disconnects and process restarts, including the case where a committed ACK never reaches the client.
- Chunk and full-file SHA-256 through OpenSSL, mutual TLS 1.3, and basename-only file access in designated directories.
- Concurrent sessions with a bounded queue, separate same-transfer admission, and graceful thread shutdown.
- Bounded pipelining with `--window 1` through `8` and a 4 MiB cap on unacknowledged payload. The default window of one preserves stop-and-wait. Fixed and adaptive chunk sizes work with either mode.
- Independent wire fixtures, sanitizer builds, a reproducible failure demo, and measured Python experiments.

## Documentation

| Goal | Guide |
|---|---|
| Install on WSL2, run manually, diagnose problems | [Setup and troubleshooting](docs/SETUP.md) |
| Understand the components, limits and recovery rules | [Architecture](docs/ARCHITECTURE.md) |
| Implement an independent client | [Protocol specification and sequence diagram](docs/PROTOCOL.md) |
| Inspect persisted state and understand crash windows | [Database schema and durability](docs/STORAGE.md) |
| Reproduce the measurements | [Benchmark methodology and results](benchmarks/README.md) |
| Compare windows 1, 2, 4 and 8 | [Pipelining benchmark and raw results](benchmarks/PIPELINING.md) |
| Verify correctness | [Test and verification evidence](docs/VERIFICATION.md) |
| Review the hardening changes and prepare an interview explanation | [Release audit](docs/AUDIT.md) |
| See the final 1.1 fixes and audit evidence | [Final 1.1 audit](docs/FINAL-1.1-AUDIT.md) |
| Practice with Wireshark, GDB and sanitizers | [Lab exercises](docs/LABS.md) |
| Walk through the project in five minutes | [Demonstration and resume notes](docs/DEMO.md) |
| Learn the code from sockets to SQLite | [File and function study guide](docs/STUDY.md) |
| Prepare for placement interviews | [100 interview questions and answers](docs/INTERVIEW.md) |
| Defend the 1.1 benchmark and recovery claims | [Pipelining placement viva](docs/PIPELINING-VIVA.md) |
| Validate your ability to change the code | [Practical examination](docs/PRACTICAL.md) |

## Scope

The engine accepts uploads on IPv4 loopback and uses one trusted lab namespace. It supports files up to 8 GiB, subject to a 64 GiB per-root reservation cap and 4,096 transfer records. Its durability model assumes a functioning Linux filesystem, one server process per output root, and operator-controlled roots and certificate paths. The adaptive strategy is experimental and its results depend on the storage and delay profile.

## Dependencies and references

OpenSSL 3 supplies TLS, certificate verification and SHA-256. Its source license is Apache-2.0. [OpenSSL license](https://openssl-library.org/source/license/)

SQLite supplies the embedded checkpoint database. The SQLite library source is released into the public domain. [SQLite copyright](https://www.sqlite.org/copyright.html)

GoogleTest is a development dependency distributed under BSD-3-Clause. RelayFlow uses installed system libraries and contains no vendored dependency source. [GoogleTest license](https://github.com/google/googletest/blob/main/LICENSE)

Read the protocol and storage documents for the TCP, OpenSSL and filesystem references used in the implementation.
