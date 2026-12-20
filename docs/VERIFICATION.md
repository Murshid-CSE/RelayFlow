# Verification results

Verification ran in an Ubuntu 24.04 Linux container under Docker Desktop and WSL2. Commands used an isolated container network with loopback available. The container toolchain used Ubuntu's signed packages staged locally because the hotspot could not reach the package mirror directly from Docker.

| Check | Result |
|---|---|
| Minimal C++ TCP echo | Passed before starting the full implementation |
| RelWithDebInfo CTest | 3 of 3 targets passed. These cover the echo, 9 GoogleTest cases and 7 Python integration cases. |
| Debug AddressSanitizer and UndefinedBehaviorSanitizer | 3 of 3 CTest targets passed with leak detection and halt-on-error enabled |
| Docker test stage | 3 of 3 CTest targets passed in the built image |
| Non-root Docker demo | Recovered a 6 MiB upload after a SIGKILL. The server retained 65,536 verified bytes and the resumed invocation submitted 6,225,920 bytes. `cmp` found identical files. |
| GDB | Stopped at `relay::Store::put` with offset 16,384 and a 2-byte chunk. The backtrace reached the out-of-order storage test. |
| Benchmark suite | 24 of 24 trials completed with the expected independent SHA-256 digest |
| GitHub Actions | Workflow prepared. No remote CI run took place. |

The normal and sanitizer logs contain the test names, durations and assertions reported by CTest. The first storage test run exposed a startup failure because SQLite's no-follow mode rejected the procfs alias used for the database path. The final implementation uses a canonical path inside the private checkpoint directory and checks that it names the same inode as the descriptor already opened by the server.

[Release CTest log](evidence/release-ctest.txt) · [Sanitizer CTest log](evidence/sanitizer-ctest.txt) · [Benchmark report](../benchmarks/README.md)

## Coverage

- A standalone socket echo validates the minimal Linux TCP setup.
- Unit tests cover header bytes, invalid lengths, metadata identity, alignment, large gaps, adaptive bounds, duplicate and out-of-order writes, corrupt stages, directory reservations and the publication crash window.
- Independent integration tests exercise fragmented frames, concurrent binary and empty uploads, same-ID admission, client death, server SIGKILL, crash before ACK, invalid paths or sizes, missing client certificates, incomplete data, backpressure, timeouts and shutdown.
- The Docker demo restarts the server and the client with preserved receiver files. It independently compares the output to the source.

The validated failures are loopback disconnects and intentional process exits. These runs did not exercise hardware power loss or performance across a WAN. The Wireshark material is a lab exercise.
