# 100 RelayFlow interview questions

Answer each question aloud from the code and the experiments before reading the answer.

## TCP and Linux sockets

**1. Why does RelayFlow need a 12-byte frame header?**

TCP exposes an ordered byte stream. The prefix carries the protocol version, message type and payload length so a reader can reconstruct application messages.

**2. Can one SSL_read_ex return bytes from multiple RelayFlow messages?**

A read can return fewer bytes than the caller requested. RelayFlow requests only the remaining bytes for its current header or body, so the next frame stays queued for the next call.

**3. What does a TCP ACK tell the sender?**

It acknowledges sequence-space bytes received by the peer’s TCP stack. The peer application may still need to verify or persist those bytes.

**4. What does the application ACK promise?**

The specific offset and length have a verified on-disk checkpoint. Replay of the same verified range can receive the same ACK.

**5. Why is socket nonblocking mode useful here?**

The application can wait with a shared deadline across repeated partial operations and keep a stalled peer from blocking one thread indefinitely during a frame.

**6. How does a nonblocking connect finish?**

EINPROGRESS means the connection is pending. Poll for writability, then read SO_ERROR to distinguish successful connection from a deferred failure.

**7. What does poll report?**

It reports descriptor readiness or events, such as an error or hang-up. The subsequent socket or TLS operation interprets the event.

**8. What does TCP_NODELAY change?**

It disables Nagle’s coalescing behavior for small writes. RelayFlow enables it because stop-and-wait depends on prompt delivery of small messages.

**9. Can a TLS read require the socket to become writable?**

Yes. OpenSSL may need to advance TLS protocol state. Always follow SSL_ERROR_WANT_READ or SSL_ERROR_WANT_WRITE rather than inferring readiness from the original call.

**10. Why ignore SIGPIPE?**

A closed peer could otherwise terminate the process on a write. Ignoring SIGPIPE allows the application to handle the failed connection as an error.

## Protocol and wire format

**11. Why serialize integers byte by byte?**

The wire format uses a defined big-endian representation. It stays independent of compiler padding, host alignment and CPU endianness.

**12. What happens if the receiver sees a huge BEGIN length?**

The header validator checks the per-type limit before allocating the body and the server closes the invalid session.

**13. Why reject reserved bits in version one?**

It ensures the message matches implemented version-one semantics and prevents treating a sender’s unknown extension as valid input.

**14. Which message binds a new connection to an existing upload?**

BEGIN carries the canonical name, size and file hash. The server derives the same transfer ID and returns its stored ranges.

**15. Why does STATE include a transfer ID?**

The client can verify that the range list belongs to the metadata it just submitted before trusting the ranges.

**16. How does an empty file travel through the protocol?**

The sender issues BEGIN, receives STATE with no ranges, then issues FINISH. The server verifies the SHA-256 digest of the empty file before DONE.

**17. What should happen when DATA arrives before BEGIN?**

The session rejects the unexpected message type. It has no reserved file or metadata against which to interpret the range.

**18. Can the client change chunk size after reconnection?**

Yes. Verified ranges use byte offsets. The client fills only missing spans while respecting alignment and the final partial chunk rule.

**19. Why must the client compare ACK ranges?**

An ACK is about one exact write. Comparing both offset and length prevents advancing progress on a mismatched response.

**20. What happens if the connection drops after DONE is sent?**

The client may retry BEGIN and FINISH. The completed file is verified again and the server can return the same DONE digest.

## Integrity, authorization and local files

**21. Why are there two levels of SHA-256?**

Per-chunk digests support checkpoint validation. The full-file digest checks final content against what the client intended to upload.

**22. Is the transfer ID a secret or authorization token?**

It is a deterministic metadata digest. The TLS peer certificate establishes authorization.

**23. What does mutual TLS require?**

Both peers present a certificate chained to the lab CA. Each verifies its peer’s expected SAN and role.

**24. Why check SAN in addition to trusting a CA?**

A CA may issue multiple certificates. Name validation binds the peer to the role RelayFlow expects.

**25. What is the lab trust boundary?**

Both processes and their private keys belong to the local operator. All trusted clients share the same upload namespace.

**26. Why restrict the basename alphabet?**

It keeps names predictable, rules out separators and dot-dot, and makes the destination a single entry under the designated root.

**27. Why use openat for user-named input files?**

It resolves the validated basename relative to a directory descriptor, independently of the working directory.

**28. What does O_NOFOLLOW protect?**

It rejects a symlink in the final path component. Operator-controlled parent directories are still part of the trust model.

**29. Why check the descriptor with fstat after open?**

It verifies the actual opened object is a regular file. O_NONBLOCK helps avoid blocking while opening an unexpected FIFO before the type check.

**30. What if a source file changes after its initial hash?**

The receiver’s final hash can fail if different content was uploaded. The client requires a stable source for a predictable transfer.

## Storage and crash consistency

**31. Where are in-progress bytes stored?**

They live in a private staging file under .relayflow named from the transfer ID.

**32. What does an SQLite checkpoint row record?**

It records a transfer ID, byte offset, length and expected SHA-256 digest.

**33. Why write by offset instead of appending?**

Explicit offsets support out-of-order ranges and idempotent retries without appending the same bytes twice.

**34. Why sync file contents before committing a row?**

After crash recovery a committed checkpoint must correspond to persisted bytes. Ordering the file sync before the commit enforces that intent.

**35. How does BEGIN handle a damaged staged checkpoint?**

It recalculates the digest of the saved range and deletes invalid incomplete rows. The client then sees the affected bytes as missing.

**36. Why use WAL mode?**

It gives SQLite a durable journal and lets external read-only observers see committed checkpoints while the server is running.

**37. What does synchronous FULL contribute?**

It asks SQLite to sync its journal at the transaction boundaries needed for durability on a functioning filesystem and storage stack.

**38. Why use a hard link for publication?**

It creates the final basename atomically on the same filesystem and fails if a file already exists at that name.

**39. Why sync the output directory?**

The file data and the existence of the final directory entry are separate persistence concerns. The sync precedes the database completion marker.

**40. What if the server crashes between linking and marking complete?**

The stage and final path can refer to the same inode. The next FINISH confirms that identity, verifies content and updates completion.

## Range algorithms and idempotency

**41. How does holes compute missing work?**

It scans sorted verified ranges and emits a gap before each uncovered range, then emits an uncovered tail if one remains.

**42. What are the time and auxiliary-space costs of holes?**

O(n) time for n checkpoints and O(g) space for g gaps.

**43. Why are gap lengths 64-bit?**

A missing interval can span an entire 8 GiB file. The chunk length alone stays within the 1 MiB framing limit.

**44. How do you prevent offset-plus-length overflow?**

Check offset against the file size and length against size minus offset before adding them.

**45. How does the store detect a duplicate?**

It finds an overlapping record and checks that offset, length and digest match exactly.

**46. Why reject partial overlaps?**

Rewriting overlapping verified bytes makes checkpoint ownership and digest validation ambiguous. Exact replays and disjoint ranges are sufficient for this protocol.

**47. Why is one indexed predecessor enough for overlap checking?**

Given non-overlapping ordered ranges, the latest one starting before the new end either overlaps or ends before the new start. All earlier ranges end no later.

**48. When may a chunk be shorter than its alignment size?**

An irregular-length chunk is allowed when its end is exactly the declared end of the file.

**49. What distinguishes idempotency from exactly-once delivery?**

A replay can reach the application multiple times. The durable state for an exact duplicate is unchanged.

**50. What is the largest theoretical range count?**

8 GiB divided by 16 KiB gives 524,288 ranges, producing a STATE body of 6,291,488 bytes including its 32-byte transfer ID.

## Concurrency and shutdown

**51. What work does the thread pool schedule?**

It schedules accepted client sockets. Each worker owns a connection until that session ends.

**52. Why bound the queue?**

A bound caps waiting descriptors and memory use under load. When full, submission waits briefly and then declines the connection.

**53. Why use a condition-variable predicate?**

Wakeups can be spurious. The predicate rechecks the shared state while holding the mutex.

**54. What is the difference between the listen backlog and the pool queue?**

The kernel backlog holds pending TCP connections. The pool queue holds descriptors already returned by accept.

**55. Why serialize storage operations behind one mutex?**

It makes filesystem and SQLite ordering easier to reason about. It also limits disk-level concurrency.

**56. Why keep a separate transfer lease?**

It stops two sessions for the same ID from planning writes from simultaneously stale STATE snapshots.

**57. How does the client react to a busy transfer?**

It treats the busy ERROR as transient and retries with bounded backoff.

**58. Why retain an active socket descriptor until removal from the active list?**

A concurrent shutdown can safely call shutdown on a descriptor still owned by the worker. A closed and reused descriptor could refer to another resource.

**59. What happens when SIGTERM arrives?**

The server stops accepting, drops queued sockets, interrupts active socket I/O and joins the workers after in-progress operations return.

**60. Why is RAII appropriate for descriptors, SQLite statements and TLS objects?**

It releases each resource through normal scope exit and exception unwinding. Move-only ownership prevents accidental double close.

## Timeouts and recovery

**61. Which failures can cause a client retry?**

Connection refusal, disconnects, network deadlines and a busy transfer lease. Protocol and integrity failures ordinarily fail the invocation.

**62. How is the backoff bounded?**

It starts at 100 ms, doubles on successive retry attempts and caps at 2 seconds. The retry count is separately capped.

**63. Why use a monotonic clock?**

A monotonic clock keeps elapsed time stable across wall clock adjustments.

**64. Why does one deadline cover both header and body?**

A peer that drips data a little at a time cannot restore its full timeout on every partial read.

**65. What if a peer stays active by sending valid frames forever?**

A per-frame deadline does not cap overall session duration. A total-session deadline or quota could help a wider deployment.

**66. How does a process restart resume an upload?**

The new invocation recomputes BEGIN metadata from the same source. STATE provides verified ranges and no local progress file is required.

**67. What happens to uncommitted bytes after a mid-write failure?**

They can remain in the staging file. No ledger row advertises them, so the client sends that range again at the same offsets.

**68. What is measured recovery time in the benchmark?**

It starts immediately before the server is killed and ends when the benchmark observes a subsequent successful resume event.

**69. Why can a retry send fewer payload bytes than the file size?**

The receiver can already hold verified ranges from a prior invocation. The client transmits the missing complement.

**70. Can sent be larger than the file size?**

Yes. Payload offered before an interrupted write may be counted again after reconnect. The counter describes application payload offered to TLS.

## Performance and experiments

**71. What sets the size of RelayFlow's sending window?**

The client accepts a window of 1–8 chunks and limits unacknowledged payload to 4 MiB. Window 1 is the baseline. Wider windows allow chunks to move while earlier durable ACKs are on the way back.

**72. How does the adaptive controller react to two fast ACKs?**

It doubles the current chunk size until the 1 MiB limit. Fast in this implementation means below 20 ms.

**73. How does the controller react to an ACK above 80 ms?**

It halves the size, rounds down to 16 KiB alignment and keeps at least one alignment unit.

**74. Why can adaptive shrink in the wrong direction?**

If latency comes mostly from a fixed delay per ACK, reducing chunk size adds more ACKs and can lower throughput.

**75. Why run a fixed 64 KiB and fixed 256 KiB baseline?**

The 64 KiB baseline starts at the same size as adaptive. The larger baseline reveals the effect of reducing the number of checkpoints.

**76. What does the benchmark throughput denominator contain?**

Client wall time covers source hashing, session setup, progress, retry delays and completion. Injected restart downtime is included in that scenario.

**77. How is measured resident memory qualified?**

The benchmark samples summed RSS about every 10 ms. A sampled peak can miss spikes and can count shared pages more than once.

**78. What does one-core CPU percentage mean?**

It is aggregate child CPU time divided by elapsed client wall time. Parallel processes can exceed 100 percent of one core.

**79. Are injected server delays equivalent to TCP packet loss?**

They emulate application-side ACK delay and slower reads. TCP segment loss would involve kernel retransmission and congestion control behavior.

**80. Why treat two trials per case as limited evidence?**

Two repeats can show reproducible observations under this setup. They give little information about variance across machines or tail behavior.

## Tests and observability

**81. Why does Python construct frames independently?**

It checks interoperability using a separate implementation and known wire bytes, reducing the chance that two C++ components share the same encoding error.

**82. How do you test partial reads in a deterministic way?**

Send an application header and body a byte at a time from the TLS fixture and assert that the receiver reconstructs the intended frame.

**83. How does a test prove incomplete writes stay unpublished?**

Send only part of a DATA frame, restart and assert the final file is absent until the client completes the missing ranges.

**84. What test covers an ACK lost after durable commit?**

The fixture delays the ACK, observes the committed chunk in SQLite, kills the server, restarts it, and checks that the next client skips the committed range.

**85. What should a duplicate test check besides ACK success?**

The stored complete file should contain the expected bytes and ranges exactly once. A conflicting overlap should fail.

**86. Why test both empty files and a partial final block?**

They exercise boundary behavior omitted by transfers that split into full regular chunks.

**87. What do ASan and UBSan help detect?**

ASan detects classes of memory safety faults such as use-after-free. UBSan reports selected undefined operations. Both require exercising relevant paths.

**88. What can Wireshark show without decrypting TLS?**

It can show TCP connections, retransmissions, timing, TLS handshake records, and encrypted record lengths.

**89. Where would you break in GDB to inspect checkpoint durability?**

Break at relay::Store::put. Inspect the offset and data length, then step through pwrite, fdatasync and the INSERT.

**90. Why separate stderr logs from the final stdout object?**

It lets shell tools parse a single result while progress and diagnostics remain visible or separately redirected.

## Design extensions and placement viva

**91. Why did pipelining leave the v1 wire format unchanged?**

The receiver already identifies each ACK by its offset and length. The 1.1 client keeps an ordered queue and matches each ACK to its head. After a disconnect it uses STATE to decide what to resubmit.

**92. How could the store reduce contention between clients?**

Separate per-transfer locking from global schema and quota updates. A design would need to preserve the data-sync and SQL-commit order.

**93. How would you add multiple users?**

Map authenticated identities to accounts, namespace their files and transfers, and apply per-account quotas and audit rules.

**94. How could abandoned partial transfers be cleaned safely?**

Track last activity, refuse cleanup of leased transfers, and use an explicit expired state with an ordered removal and recovery procedure.

**95. Could you run the current implementation on Windows directly?**

The code uses POSIX file and socket APIs and Linux behavior such as flock and hard links. Use Ubuntu WSL2 or Linux containers.

**96. Why does the project avoid relying on Windows-mounted files for its lab?**

Filesystem translation can alter permission and sync behavior. A Linux filesystem keeps the implementation and exercises within the tested semantics.

**97. How would you verify behavior on a higher-latency link?**

Run controlled locally owned network experiments with an isolated link, compare repeated trials, and separate network delay from application and storage delay.

**98. What metric would reveal the cost of fdatasync?**

Instrument per-chunk time around fdatasync and SQL commit and compare the distributions under the same workload.

**99. What would strong power-loss validation require?**

A controlled persistence test environment that can cut power or emulate storage failure, followed by checking the ledger, files and filesystem behavior.

**100. What is the central engineering result you can explain in an interview?**

Show a committed range surviving a process restart and prove the client skips it using STATE. Corroborate with the sent-byte count and an independent final digest.
