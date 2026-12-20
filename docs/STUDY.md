# RelayFlow study guide

Study in this order. Compile locally and make one prediction before running each exercise.

## 1. Learn the socket lifecycle in `labs/first_tcp.cpp`

Read the example from the listener setup through the echo. The server binds an IPv4 loopback socket to port zero, so the kernel picks a port. The listening descriptor accepts a separate connection descriptor. The main thread connects, sends a byte, receives its echo and joins the worker thread. Try describing why closing the listener and closing the accepted connection have different effects.

A socket descriptor is an integer reference to kernel state. TCP makes a byte stream, so a read may return fewer bytes than requested even when the rest will eventually arrive. Over TLS, a socket becoming readable can also mean an alert or EOF. At every layer, reason separately about readiness, bytes consumed, and the meaning of an application acknowledgement.

## 2. Read `include/relay/common.hpp` and `src/common.cpp`

- `Fd` acquires a descriptor by construction. Its destructor closes the descriptor. Move construction and assignment transfer ownership and leave the old object at -1. Copying would give two owners the same integer.
- `Sha256` wraps an OpenSSL EVP context. `digest` hashes an in-memory message. `hash_file` streams the declared size in bounded blocks. `read_at` loops on `pread` and retries EINTR. Explicit offsets avoid depending on an implicit descriptor cursor.
- `hex` encodes digest bytes. `transfer_id` hashes the canonical metadata encoding. `validate` enforces the name alphabet and file size. `check_chunk` checks alignment and bounds with subtraction before computing an end offset.
- `quote` escapes log strings and `log` serializes whole JSON lines across workers. `parse` checks option names, numeric ranges, duplicates and per-role flags. The small `integer` helper rejects partially parsed numeric values.

Read the empty-file test, then explain how the digest can distinguish a zero-length file from an absent file.

## 3. Trace `include/relay/protocol.hpp` and `src/protocol.cpp`

- `Type` names the wire messages. `append` writes unsigned big-endian fields. `number` and `decode_hash` validate bounds before reading.
- `header` builds the 12-byte wire prefix. `parse_header` validates magic, version, reserved bits and per-type length through `validate_length`. The parser uses fixed-width offsets because C++ structs can contain padding.
- `encode_meta` and `decode_meta` share the canonical representation. `encode_range` builds the precise ACK. `encode_state` writes the transfer ID and sorted verified ranges. `decode_state` checks identity and decodes the ledger.
- `holes` walks sorted non-overlapping ranges. It returns gaps in O(n) time, O(g) extra space for g gaps. Gap lengths are 64-bit even when chunk lengths are 32-bit. An 8 GiB file may begin as one large gap.
- `ChunkSizer::observe` halves after an ACK above 80 ms, doubles after two below 20 ms, and respects the alignment and bounds. Adaptation changes payload size. OpenSSL and TCP still control TLS records and transport behavior.

On paper, derive STATE and the gaps for a 32,771-byte file with just the second 16 KiB saved. Check the answer in `tests/core_test.cpp`.

## 4. Study `include/relay/transport.hpp` and `src/transport.cpp`

- `tls_context` loads a CA, a role certificate and private key. `Channel` attaches a socket, requires the configured SAN, and performs the mutual TLS handshake. OpenSSL implements the TLS cryptography, certificate logic and record layer.
- `tcp_socket` creates a nonblocking descriptor. `local_address` builds a loopback socket address. `connect_local` waits on EINPROGRESS then checks SO_ERROR. `listen_local` binds and listens with SO_REUSEADDR for quick restart.
- `wait_socket` polls until the same monotonic deadline and computes its timeout from a single clock reading. It never hands a negative timeout to `poll`. `check_time` enforces the budget even when reads keep making small amounts of progress. `deadline` starts a fresh budget for a handshake or frame.
- `wait_for_tls` decodes WANT_READ and WANT_WRITE using SSL_get_error. It waits for the readiness OpenSSL requested, which can differ from the operation the caller originally attempted.
- `read_exact` and `write_all` advance by the exact byte count. `send` uses the same deadline across header and body. `receive` validates expected message types and sizes before allocating. `goodbye` attempts a TLS close notification without blocking on the peer.
- `--read-delay-ms` slows the server's reads for DATA bodies. TLS will segment payloads internally, so the number of read calls can vary by run.

Read the [OpenSSL read API](https://docs.openssl.org/3.0/man3/SSL_read/), [write API](https://docs.openssl.org/3.0/man3/SSL_write/), and [hostname verification API](https://docs.openssl.org/3.0/man3/SSL_set1_host/).

## 5. Trace the server

In `src/server.cpp`, `main` registers signal handlers and calls `serve`. `request_stop` sets a lock-free flag. The accept loop polls with a short interval. A `Sessions::Lease` reserves one transfer ID during a session and releases it during stack unwinding. `session` enforces BEGIN, DATA and FINISH ordering, delegates persistence and sends replies. It distinguishes transient disconnects from application errors.

In `include/relay/pool.hpp` and `src/pool.cpp`, `Pool` starts a fixed number of workers. `submit` transfers socket ownership into a bounded queue, waiting briefly for space. `work` waits using a condition-variable predicate, removes a socket, calls the handler outside the queue mutex, then removes it from the active list. `stop` closes queued sockets, shuts down active socket I/O and joins every thread. The worker keeps ownership of its active descriptor until after it leaves the active list.

Draw the number of descriptors held by one listener, four workers and a full queue of sixteen. Explain where the kernel listen backlog fits and why it has a separate count.

## 6. Follow persistence

In `include/relay/store.hpp` and `src/store.cpp`:

- `Store::Impl` opens and validates the directories, acquires the process lock, and initializes SQLite. The root and stage descriptors act as anchors for file operations. SQLite's canonical path stays inside the owner-controlled directory.
- `require_system` and `require_sql` turn failures into exceptions. `execute` runs fixed SQL. `Statement` binds text and integers and finalizes prepared statements. `Transaction` rolls back on destruction unless committed.
- `file_status` checks regular files. `directory_status` enforces ownership and write permissions. `write_at` retries partial writes and writes at an explicit offset. `stage` opens or creates a deterministic staging filename. `verify_final` checks size and digest. `clean_stage` removes the private staging name and syncs the directory.
- `completed` reads the completion flag. `checkpoints` enumerates sorted rows. `begin` reserves a name or reopens a prior transfer and revalidates its checkpoints. It removes invalid incomplete checkpoints transactionally.
- `put` validates digest and offsets, recognizes an exact replay, writes and syncs data, and inserts the checkpoint. Index order lets it check the last record that starts before the incoming range ends. If that record ends before the incoming range starts, all earlier non-overlapping records also end before it.
- `finish` checks coverage and full-file digest, makes the output visible with a hard link, syncs the directory, commits completion and cleans up the extra filename. If a full upload fails the digest check before publication, it clears staging data and range rows so the same transfer can be retried. `require_unpublished` prevents that reset when a destination entry is visible.

The WAL, storage sync and file publication solve different problems. Work through every row in the [crash window table](STORAGE.md). For each row, state whether the client can skip the bytes, whether the final path is visible, and what the next BEGIN and FINISH do.

## 7. Follow the client in `src/client.cpp`

`main` validates options and returns a failing exit code on exceptions. `upload` validates the input path and hashes the source. It sends BEGIN, reads STATE, inverts saved ranges into gaps, calls `send_missing`, then sends FINISH and checks DONE. `send_missing` tracks a cursor across gaps and an ordered queue of outstanding ranges. Each valid ACK frees one slot. `expect` handles ERROR responses and lets `busy` use the retry path. A new connection gets a fresh state snapshot and starts with an empty queue. `sent` counts payload offered to TLS, including data in a send interrupted before a complete frame reaches the server.

For one local transfer, jot down `verified`, `sent` and `remaining` at the first ACK, after resume, and on completion. Explain why `sent` can be greater than or smaller than the original file size in a particular invocation.

## 8. Study tests and experiments

| File | What to learn |
|---|---|
| `tests/core_test.cpp` | Known input and expected outputs for binary framing, range arithmetic, SHA-256, names, and the adaptive controller. |
| `tests/store_test.cpp` | Temporary-root fixtures, overlap and duplicate checks, corruption recovery, name reservation, and the publication crash window. |
| `tests/integration.py` | Independent wire encoding with Python `struct`, Python TLS, disposable PKI, fragmenting input, concurrency, and intentional local process death. |
| `benchmarks/bench.py` | `trial` runs an isolated case, `wait_for` observes progress, `rss` samples procfs, `cpu` reads child process usage, `sha` independently verifies results, `chart` plots medians, and `main` varies strategies and orders cases. |
| `scripts/certs.sh` | `issue` creates separate server and client certificates with role-specific EKUs and SANs. |
| `scripts/demo.sh` | `wait_event` observes readiness and the first progress event, while `cleanup` shuts down remaining local processes and deletes the generated lab. |
| `CMakeLists.txt` | Builds the common library, two CLIs and test binaries. CTest also launches the Python integration suite. |
| `Dockerfile` and `.dockerignore` | Reproducible Ubuntu toolchain image, separate test and demo targets, and exclusions for generated files. |
| `.github/workflows/ci.yml` | Normal and sanitized Linux builds, crash demo and container build/test. |
| `.gitignore` and `.gitattributes` | Keep generated secrets and binary outputs out of version control and preserve Linux-friendly text endings. |

## 9. Check your understanding

Start with the [first lab](LABS.md), then run the scenario from the [five-minute demo](DEMO.md). Practice reproducing the wire and disk states without looking at the implementation. Answer the [interview questions](INTERVIEW.md) aloud and finish with an independent [coding assignment](PRACTICAL.md).
