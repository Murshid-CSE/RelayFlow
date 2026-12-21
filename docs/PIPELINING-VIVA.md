# RelayFlow 1.1 placement viva

Use this supplement with the [100 core interview questions](INTERVIEW.md), the [five-minute demo](DEMO.md), and the [raw measured results](../benchmarks/PIPELINING.md). Rehearse each answer in your own words and trace the corresponding code before using the resume claims.

## Results for interview discussion

| Test condition, 4 MiB file and 64 KiB chunks | Window 1 | Window 2 | Window 4 | Window 8 |
|---|---:|---:|---:|---:|
| Direct loopback median MiB/s | 7.05 | 7.72 | 7.73 | 7.73 |
| Added 40 ms round-trip delay, median MiB/s | 1.18 | 2.19 | 3.93 | 5.60 |
| Restart median recovery, ms | 309.6 | 310.3 | 312.6 | 309.2 |
| Previously submitted payload sent again, KiB | 0 | 64 | 192 | 448 |

Two repeats per condition produced 24 total trials. The Linux Docker/WSL2 experiment used a transparent local relay with 20 ms of delay in each direction. The restart trials intentionally waited 250 ms before restarting the receiver. In every restart trial the ledger contained 64 KiB, and the reconnect submitted the remaining 4,128,768 bytes. The observed SHA-256 matched the original file in every trial. The published 1.1 figures describe these local conditions.

## Questions with model answers

**1. Why did throughput improve by about 4.8× instead of 8×?**

An eight-chunk window overlaps application ACK round trips. The ideal latency-only rate for 64 KiB chunks at 40 ms would be about 12.5 MiB/s with eight chunks outstanding. TLS, file syncing, SQLite commits, hashing, startup and scheduling also consume time. The measured window-8 median was 5.60 MiB/s versus 1.18 for window 1.

**2. Why do direct loopback results stop improving around window 2?**

The direct loopback round trip is short. This receiver commits each chunk in order. Storage synchronization and database writes can dominate as the window grows. The measured loopback medians for windows 2–8 were close to 7.7 MiB/s. Two repeats are too few to rank differences of hundredths of a MiB/s.

**3. How is the window related to the bandwidth-delay product?**

At a given rate, bandwidth multiplied by RTT estimates bytes needed in flight to keep a path busy. With the measured 40 ms artificial RTT, a latency-only estimate for window 4 is 256 KiB / 0.04 s, or 6.25 MiB/s. Other processing limits reduce the actual rate. The application window also waits for persistence, so it operates on application ACK latency.

**4. What does the 4 MiB cap guarantee?**

The sum of outstanding DATA payload lengths per client invocation is bounded by 4 MiB. The count is also bounded by the configured window of at most eight. Eight 1 MiB chunks cannot all be outstanding. The integration case reaches exactly four 1 MiB chunks. TLS and kernel buffers, range snapshots, and working buffers contribute additional memory.

**5. How do you retire a pending range?**

In `send_missing` the deque holds offsets, lengths and submission times. The receiver commits each frame in arrival order. The client matches the ACK offset and length to the head. An ACK for a later pending range is a protocol error. Only matching the head increments verified progress and releases the slot. FINISH is sent after the queue drains.

**6. What happens when the receiver dies with eight outstanding chunks?**

For the hosted 512 KiB example, eight 64 KiB chunks were submitted and ACKs were withheld. SQLite showed the first 64 KiB committed. On restart STATE reported those bytes, so only 448 KiB were submitted again. The independent destination digest matched the generated file.

**7. How can data be durable if its ACK never arrived?**

The server performs the file sync and commits its ledger before writing the ACK. A process can die in that interval. A transport ACK only confirms reception by the remote TCP stack. STATE after reconnect is the authoritative list of verified durable ranges.

**8. How do you distinguish resumed bytes and retransmitted bytes?**

The 4 MiB restart experiment always resumes from 64 KiB and sends 4,128,768 missing bytes afterward. With a window of eight, 448 KiB of that complement had already been submitted to TLS before the crash. The client can also submit bytes whose frame never reaches the peer. Application submission counts exclude protocol headers, TLS overhead and TCP retransmissions.

**9. How did you demonstrate correctness independently?**

The Python fixture sends explicit v1 frames, observes SQLite after a commit, and kills the process while an ACK is withheld. It uses a real client retry and compares the completed file against the original bytes and independent SHA-256. The full benchmark similarly verifies every output. The test also checks the exact count of bytes sent following resumed STATE.

**10. What does 309–313 ms recovery mean?**

It is the median time from the kill request to observing the next successful resume event, across the four window sizes. The planned server downtime is 250 ms, and the measured number also includes reconnect attempts and harness observation latency. It describes this failure model and machine only.

**11. Why does RelayFlow 1.1 remain compatible with the older server?**

The serialized server already accepted a sequence of DATA frames and returned offset-and-length ACKs. The new client changes the sending schedule without changing the wire format, storage schema, or ACK durability ordering. Both directions were tested using the archived 1.0.1 engine.

**12. How do adaptive chunk sizing and the fixed window interact?**

The adaptive controller samples elapsed time through each durable ACK and changes chunk size for subsequent sends. Pending entries retain their original ranges. Waiting behind earlier chunks contributes to the sampled latency. Adaptive mode is experimental. The 1.1 window benchmark fixes every chunk at 64 KiB to isolate the effect of window size.

**13. How were CPU and memory measured?**

CPU combines user and system seconds of the client and server processes in one trial. RSS is sampled every few milliseconds and records their maximum combined resident memory. Sampling can miss brief peaks and count shared pages twice. The benchmark excludes the Python relay and harness from these process measurements.

**14. What would you change for the next engineering iteration?**

I would first measure a bounded window using an isolated link with changing bandwidth, jitter and loss. I would compare alternative window control and durable ACK batching, preserving replay checks and explicit byte limits. I would test recovery under each new storage-ordering rule before making claims about stronger failure models.

## Whiteboard exercise

Assume a file of eight equal chunks and a sending window of four. The first server has committed ranges 0 and 1, but the client has received neither ACK. Draw the pending deque, kill the server, then draw the new STATE and the next four ranges. Calculate how many of those new submissions repeat work already offered to the first connection. Finally explain what would happen if either committed range failed validation on restart.

Answer after attempting the exercise. STATE contains 0 and 1, the next deque starts with 2, 3, 4 and 5, and two of those were already submitted. If a committed range fails the restart hash check it is removed from the ledger and included in the missing spans.
