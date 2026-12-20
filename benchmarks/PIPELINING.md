# RelayFlow 1.1 pipelining benchmark

Build the 1.1 Linux client and server, then run these commands from the project root.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build -j
python3 benchmarks/pipelining.py --bin build --out benchmarks/local-results/pipelining
```

The default suite runs 24 transfers using a deterministic 4 MiB file and fixed 64 KiB chunks. It uses two trials per window and scenario, with a seeded shuffle. Each trial starts an isolated receiver directory. The benchmark rejects any finished file whose SHA-256 disagrees with the original payload or the client’s result.

| Mode | Conditions |
|---|---|
| Loopback | The client connects directly to the receiver inside the test environment. |
| Delayed link | A loopback TCP relay adds 20 ms in each direction by default. It queues received byte slices and forwards them in order when each slice’s delay expires. Several slices can wait for delivery at once. Mutual TLS still runs end to end between the C++ client and server. |
| Restart | The receiver pauses before sending its first application ACK. The harness waits for the client to fill its window and independently observes the first committed chunk in SQLite before sending SIGKILL. It restarts the receiver against the same directory after 250 ms. The live client reconnects and must send precisely the bytes outside the verified checkpoint. |

The delayed link leaves the server’s chunk processing unchanged. The restart mode uses the ACK pause only to stage a deterministic crash. After restart, the receiver runs without the pause.

## Measurements

- **Throughput** divides original file size by wall time from client launch to completion. It includes TLS handshakes and source hashing, plus planned downtime and retries in restart trials.
- **CPU** sums user and system CPU time of the client and all server processes in a trial. It includes server startup and shutdown and excludes the Python harness and relay.
- **Sampled RSS** records the maximum combined client and server resident memory observed at roughly 5 ms intervals. It can miss short peaks and count shared pages more than once.
- **Pipeline peak** tracks submitted but unacknowledged application payload. Frame headers, TLS records and kernel socket buffers are outside this byte count.
- **Recovery time** runs from the kill call to the next successful STATE event on the client’s automatic retry. It includes the intentional 250 ms downtime. The harness reads the resumed checkpoint and confirms the client skips exactly the independently observed durable bytes.
- **Resent submitted bytes** count payload successfully handed to TLS before the crash that still needed to be submitted after recovery. These bytes may have been buffered or discarded when the server stopped. The metric describes application submissions.

The relay models fixed delay on a local path. Results vary with CPU scheduling and filesystem sync performance. It leaves bandwidth, jitter, packet loss and Internet congestion outside this experiment. With two repeats, use these results as a demonstration of the tested lab conditions.

## Published 1.1 run

All 24 transfers passed SHA-256 verification in Ubuntu 24.04 under Docker Desktop and WSL2. The 20 ms delay in each direction raised the time per round trip by roughly 40 ms. Median throughput for windows 1, 2, 4 and 8 on that path was **1.18, 2.19, 3.93 and 5.60 MiB/s**. On direct loopback, windows 2, 4 and 8 each reached roughly 7.7 MiB/s, so the larger windows added little under those conditions.

In each of the eight restart trials, SQLite had one committed 64 KiB chunk when the receiver died. The client resumed from 65,536 verified bytes and submitted exactly 4,128,768 missing bytes. Window 8 had submitted 448 KiB that had to be submitted again. Recovery medians ranged from roughly 309 to 313 ms with 250 ms of planned downtime. Combined sampled RSS medians ranged from 20.33 to 20.83 MiB.

[Measured summary](pipelining-results/summary.md) · [Raw trials and environment](pipelining-results/trials.json) · [CSV](pipelining-results/trials.csv)
