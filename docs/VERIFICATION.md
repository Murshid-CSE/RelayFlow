# RelayFlow 1.0.1 verification results

Verification ran in an Ubuntu 24.04 Linux container under Docker Desktop and WSL2. Commands used an isolated container network with loopback available and a cached Ubuntu toolchain. The normal and sanitizer builds treated compiler warnings as errors.

| Check | Result |
|---|---|
| Minimal C++ TCP echo | Passed before starting the full implementation |
| RelWithDebInfo CTest | 3 of 3 targets passed in three consecutive runs. Each run covers the echo, 12 GoogleTest cases and 11 Python integration cases. |
| Debug AddressSanitizer and UndefinedBehaviorSanitizer | All 24 checks and the crash demo passed with leak detection and halt-on-error enabled |
| Docker test stage | 3 of 3 CTest targets passed in the built image |
| Non-root Docker demo | Recovered a 6 MiB upload after a SIGKILL. The server retained 65,536 verified bytes and the resumed invocation submitted 6,225,920 bytes. `cmp` found identical files. |
| GDB | Stopped at `relay::Store::put` with offset 16,384 and a 2-byte chunk. The backtrace reached the out-of-order storage test. |
| Original-release compatibility | Built v1.0.0 from the verified source ZIP at commit `4d8ff6b`. After a server kill, v1.0.1 reopened the same output root. The new client transferred one missing byte for the 16,385-byte partial upload and zero for a previously published file. Both outputs matched. |
| Benchmark suite | 24 of 24 trials completed with the expected independent SHA-256 digest |
| GitHub Actions | [Public workflow results](https://github.com/Murshid-CSE/RelayFlow/actions/workflows/ci.yml) |

The normal and sanitizer logs contain the test names, durations and results reported by CTest. The [audit report](AUDIT.md) documents the regression reproduced against the original checkpoint logic and the changes that resolved it.

[Release CTest log](evidence/release-ctest.txt) · [Sanitizer CTest log](evidence/sanitizer-ctest.txt) · [Benchmark report](../benchmarks/README.md)

## Coverage

- A standalone socket echo validates the minimal Linux TCP setup.
- Unit tests cover header bytes, invalid lengths, metadata identity, alignment, large gaps, adaptive bounds, duplicate and out-of-order writes, corrupt stages, publication recovery, whole-file mismatch recovery and the logical reservation cap.
- Independent integration tests exercise fragmented frames, concurrent binary and empty uploads, same-ID admission, client death, server SIGKILL, loss of a durable ACK, invalid paths or sizes, both sides of TLS trust, a partial frame deadline, maximum-sized chunks under slow reading, and retry after whole-file mismatch.
- The Docker demo restarts the server and the client with preserved receiver files. It independently compares the output to the source.

The validated failures are loopback disconnects and intentional process exits. These runs did not exercise hardware power loss or performance across a WAN. The Wireshark material is a lab exercise.
