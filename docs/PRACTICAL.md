# RelayFlow practical examination

**Time** 120 minutes. Use a disposable working copy and local lab data. Keep commits small. Turn in a patch, tests, and a one-page description of assumptions. Begin with a clean build and passing original tests.

## Task 1 — Decode a session (15 marks)

Build a small Python decoder for a saved plaintext v1 header and body provided by the integration fixture. Print type, expected body size and range for a DATA frame. Verify big-endian encoding with a hand-calculated fixture. Reject a truncated header, nonzero reserved bits and an invalid length. Use artificial fixtures for the application protocol and encrypted packet captures for TCP/TLS observations.

## Task 2 — Add progress reporting (20 marks)

Add an optional `eta_seconds` field to the progress log with a documented convention when speed is zero. Use remaining verified bytes and the measured speed. Keep the existing contract for stdout and other JSON fields. Include tests for zero-length files, final progress and client retry.

## Task 3 — Restart fault injection (25 marks)

Make a test harness that interrupts the server after a verified DATA commit and before the ACK arrives. Use a local deterministic marker such as querying the ledger in the delayed-ACK setup. Restart against the same directory. Report the original size, verified bytes at resume, submitted bytes after resume and the final independent digest. Repeat with a break mid-body and explain the difference.

## Task 4 — Diagnose a storage-ordering regression (25 marks)

In a scratch branch, place acknowledgement before the store call in a copy of the server handler. Make an integration fixture kill the server between those operations with a controlled pause. Compare the observed result to the original order. Repair the regression and show the assertion that distinguishes both behaviors. Do not use the modified branch for production or demonstration.

## Task 5 — Compare one extra strategy (15 marks)

Implement a second experimental sizing rule or policy threshold. Keep the fixed policy available. Run identical payloads under normal loopback and slow read, with at least two trials per configuration. Discuss median throughput, payload, and variance. Give one reason the new rule might lose under a workload you did not test.

## Rubric

Award full marks for behavior backed by independently checked results and a clear explanation. Deduct up to half of each task for missing tests or hidden hardcoded outputs. In the viva, draw the byte range ledger, explain what the TCP ACK guarantees, and name the first operation after which RelayFlow may safely acknowledge a chunk.

## Independent follow-up assignments

- Add a machine-readable local status command that opens a stopped server's SQLite database read-only. Preserve prepared bindings and reject a malformed transfer ID.
- Implement a per-client total session duration and compare it with the current frame deadline. Exercise a client that maintains valid frame progress but exceeds the session deadline.
- Write a randomized valid-range generator with a byte-map oracle. Compare the expected complement to `holes` without sharing implementation logic.
- Design a new wire version for pipelined acknowledgements. Present the failure recovery, ordering and memory bounds before writing code.
