# Five-minute demonstration

**0:00–0:45** Open the README architecture diagram. Explain that TCP ACKs acknowledge transport bytes. RelayFlow ACKs a chunk after the server has verified, synced and committed it.

**0:45–1:30** Show the wire table and trace BEGIN, STATE, DATA, ACK, FINISH and DONE. Explain the canonical transfer ID and why range checkpoints let a restarted client choose a different chunk size.

**1:30–2:45** Run `bash scripts/demo.sh build`. Point to the initial progress event, the deliberate server termination and the verified bytes in the next STATE. Compare `size` and `sent` in the final JSON. Show the matching digest and byte comparison.

**2:45–3:30** Open the tests. Show incomplete-frame recovery, an ACK lost after SQLite commit, and an out-of-order checkpoint. Run `ctest --test-dir build --output-on-failure`.

**3:30–4:20** Show the [pipelining measurements](../benchmarks/PIPELINING.md) and the restart rows. Explain why added round-trip delay changes the value of a larger window. Give the limits of a local experiment with two trials per condition.

**4:20–5:00** Open the hosted demo and choose the restart scenario with a window of four. Compare the pending bytes at interruption, the durable checkpoint, and the bytes resubmitted after restart. Larger windows can improve throughput and can put more unverified data at risk of resubmission.

## Resume bullet options

- Developed a C++17/Linux resumable TCP file-transfer engine using mutual TLS, SHA-256, durable SQLite checkpoints and a bounded worker pool.
- Implemented a configurable 1–8 chunk pipeline with a 4 MiB outstanding payload limit. Improved median throughput from 1.18 to 5.60 MiB/s (4.8×) on a synthetic 4 MiB transfer with 64 KiB chunks and 40 ms added round-trip delay.
- Verified all 24 benchmark trials using independent SHA-256 checks. Recovered a 4 MiB transfer after SIGKILL with median recovery times of 309–313 ms, including 250 ms of planned downtime, by resending only ranges missing from durable STATE.
- Built and hosted an interactive demo that executes the actual C++ client and receiver. Demonstrated eight outstanding chunks, a 64 KiB recovered checkpoint and 448 KiB submitted again after server death on a 512 KiB sample.

Use the measured figures from the benchmark report when discussing a specific trial. Keep the environment and injected delay attached to any numbers you present.

## Be ready to defend the numbers

- The 4.8× comparison uses medians of two trials per window under the same controlled delay. Direct loopback reached about 7.7 MiB/s across windows 2, 4 and 8, so a larger window will not guarantee a speedup on other paths.
- The 4 MiB application payload limit excludes framing, TLS buffers, socket buffers and the checkpoint snapshot. The queue holds range metadata and send times. The benchmark's separate RSS measurement includes both C++ processes.
- A durable range can survive even if its application ACK was lost. Explain how the retry receives STATE and computes the gaps. Keep the hosted 512 KiB exercise distinct from the 4 MiB benchmark and 6 MiB command-line demo.
