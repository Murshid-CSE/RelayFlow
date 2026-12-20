# RelayFlow performance experiments

Run from the project root after a release or RelWithDebInfo build.

```bash
python3 benchmarks/bench.py --bin build --out benchmarks/local-results --mib 4 --repeat 2
```

The suite uses one deterministic binary input and new local directories for every trial. It checks each output against an independent Python SHA-256 digest. Strategies are fixed 64 KiB, fixed 256 KiB, and adaptive from 64 KiB. A seeded shuffle varies trial order.

| Scenario | Conditions |
|---|---|
| Loopback | Default server and storage on Linux container loopback |
| Delay | 90 ms injected before each DATA ACK, after the durable write |
| Slow read | 10 ms delay per DATA body read attempt, at most 16 KiB per read |
| Restart | 8 ms sender pause per chunk to observe progress, then SIGKILL around one-quarter verified, 250 ms downtime, and restart on the same output root |

## RelayFlow 1.0.1 measurements

Ubuntu 24.04.5 userspace in Docker Desktop on the WSL2 Linux kernel 6.6.87.2, x86-64 AMD Ryzen 7 7730U, GCC 13.3, OpenSSL 3.0.13 and SQLite 3.45.1. Two trials for each of the 12 combinations used a 4 MiB file. All 24 outputs matched the independent digest.

| Scenario | Fixed 64 KiB | Fixed 256 KiB | Adaptive |
|---|---:|---:|---:|
| Loopback median MiB/s | 7.39 | 18.48 | 18.48 |
| Delay median MiB/s | 0.63 | 2.32 | 0.16 |
| Slow read median MiB/s | 1.02 | 1.32 | 1.06 |
| Restart median MiB/s | 2.84 | 5.79 | 5.94 |

In the six restart trials, the next successful STATE was observed **0.314–0.325 seconds** after starting the kill operation. That includes the intentional 250 ms downtime and client retry timing. Both fixed strategies resumed with **1,048,576 bytes verified** and submitted **3,145,728 bytes** after resume. Adaptive resumed with **1,441,792 bytes verified** and submitted **2,752,512 bytes** after resume. The kill condition observes the first recorded progress at or above one quarter. Chunk boundaries let adaptive pass that threshold before the signal. Each restarted transfer sent exactly the missing complement after its successful resume event.

In loopback trials, the sampled aggregate RSS peak across both processes reached approximately 21–23 MiB depending on strategy. Mean aggregate CPU time for the two trials was 0.23 seconds for fixed 64 KiB, 0.14 seconds for fixed 256 KiB and 0.16 seconds for adaptive. The complete CPU, RSS, chunk size and restart measurements are in the raw data.

The injected fixed ACK delay caused the controller to converge to 16 KiB chunks. More checkpoints meant more delay per MiB, so adaptive fell below both fixed baselines. On loopback, fewer checkpoints helped larger chunks. The test is small and conditions favor local storage and TLS. Separate measurement on a real authorized link would be needed to estimate network performance.

## Metric definitions

- **Throughput** uses file size divided by time from client start to completion. It includes hashing, handshake, retries and restart downtime where applicable.
- **Recovery time** runs from the kill call to observation of a successful resume event. The harness polls logs about every 5 ms.
- **CPU** includes both child processes and all server incarnations in a trial. The percentage divides by client wall time and uses one CPU core as 100%. Server startup and shutdown add CPU time to that denominator convention.
- **RSS** is sampled from Linux procfs about every 10 ms. It is the peak of summed client/server resident memory samples and can miss brief spikes or count shared pages more than once.
- **Payload submitted** counts data offered to TLS by the client across attempts. It excludes framing, TLS and TCP overhead. Bytes after resume use the difference between the final count and the count logged at the first successful resumed STATE.

[Raw CSV](results/trials.csv) · [Raw JSON and environment](results/trials.json) · [Throughput chart](results/throughput.svg)
