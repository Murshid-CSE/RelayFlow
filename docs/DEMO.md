# Five-minute demonstration

**0:00–0:45** Open the README architecture diagram. Explain that TCP ACKs acknowledge transport bytes. RelayFlow ACKs a chunk after the server has verified, synced and committed it.

**0:45–1:30** Show the wire table and trace BEGIN, STATE, DATA, ACK, FINISH and DONE. Explain the canonical transfer ID and why range checkpoints let a restarted client choose a different chunk size.

**1:30–2:45** Run `bash scripts/demo.sh build`. Point to the initial progress event, the deliberate server termination and the verified bytes in the next STATE. Compare `size` and `sent` in the final JSON. Show the matching digest and byte comparison.

**2:45–3:30** Open the tests. Show incomplete-frame recovery, an ACK lost after SQLite commit, and an out-of-order checkpoint. Run `ctest --test-dir build --output-on-failure`.

**3:30–4:20** Show the [pipelining measurements](../benchmarks/PIPELINING.md) and the restart rows. Explain why added round-trip delay changes the value of a larger window. Give the limits of a local experiment with two trials per condition.

**4:20–5:00** Open the hosted demo and choose the restart scenario with a window of four. Compare the pending bytes at interruption, the durable checkpoint, and the bytes resubmitted after restart. Larger windows can improve throughput and can put more unverified data at risk of resubmission.

## Resume bullet options

- Built RelayFlow, a C++17 TCP/TLS file transfer engine with SQLite checkpoint recovery, binary framing, and a bounded worker pool.
- Implemented idempotent range writes and verified a 6 MiB transfer recovered from server termination while resending only missing bytes. Added regression coverage for whole-file mismatch recovery, TLS trust validation and frame deadlines.
- Benchmarked 1, 2, 4 and 8 chunk windows under direct loopback, added latency and forced server death. Measured throughput, CPU time, sampled RSS, recovery time and payload resubmitted after resume.

Use the measured figures from the benchmark report when discussing a specific trial. Keep the environment and injected delay attached to any numbers you present.
