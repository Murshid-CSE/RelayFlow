# RelayFlow 1.0.1 audit

This audit used the original local release as the baseline. It reviewed framing and TLS, session admission and deadlines, file boundaries, checkpoint ordering, publication, Linux and Docker setup, and the evidence used in placement materials.

## Findings and fixes

| Finding | Impact | Change and verification |
|---|---|---|
| Whole-file mismatch could strand an upload | Individually valid chunk digests could produce the wrong overall file. After FINISH rejected it, BEGIN advertised all the existing checkpoints and rejected a corrected replay. | Confirmed the failure on the original storage implementation. The server now resets unpublished staging data and its ledger. Regression tests recover the same transfer after restart and ensure an existing destination entry remains untouched. |
| Deadline could cross between two clock reads | If scheduling paused the thread after checking expiry, the next reading could produce a negative poll timeout. | The expiry check and timeout now use one monotonic clock snapshot. A wire test sends a valid request in fragments across the deadline and confirms the worker becomes available again. [Linux poll manual](https://man7.org/linux/man-pages/man2/poll.2.html) |
| SQLite could report a journal mode other than WAL | Startup issued the WAL pragma without checking the returned mode, which could violate the documented storage assumption. | Startup reads the result and requires WAL. The storage and integration suites exercise initialization and recovery with WAL. [SQLite journal mode](https://sqlite.org/pragma.html#pragma_journal_mode) |
| TLS sender normally saw whole-buffer success from OpenSSL | The partial-write loop existed, but successful partial writes were uncommon with the default OpenSSL mode. | Enable the library's partial-write mode and run a 1 MiB chunk through a slow TLS reader. The fixture checks complete file equality. [OpenSSL mode documentation](https://docs.openssl.org/3.0/man3/SSL_CTX_set_mode/) |
| The demo could pass without proving that data was skipped | A byte-for-byte result alone could also come from a full retransmission. | The demo asserts that STATE reported a nonzero checkpoint and that the resumed client submitted exactly the remaining payload. |
| Boundary coverage needed two additional checks | The automated suite did not isolate a full logical reservation or exercise an unrelated CA using the C++ client. | Added coverage for the 64 GiB reservation cap without allocating payloads, and for rejection of a server signed by a different lab CA. |

The v1 wire representation and SQLite schema remain compatible. For measurements and command results, see the [verification record](VERIFICATION.md) and [benchmark report](../benchmarks/README.md).

## Explain the audit in an interview

**Opening.** I built a resumable transfer engine around verified byte ranges. During the audit I reproduced a case where valid chunk digests could leave a transfer stuck after whole-file validation failed.

**Explain the fix.** When no final name exists, FINISH resets staged contents and clears the range ledger. If the process dies between those operations, BEGIN revalidates any surviving checkpoint rows. If a final name is already visible, the server preserves it and returns an error.

**Show your proof.** Run the targeted storage test, then the restart integration case and the live crash demo.

```bash
./build/unit_tests --gtest_filter='DiskTest.CanRetryAfterWholeFileMismatch:DiskTest.MismatchLeavesPublishedInodeUntouched'
python3 tests/integration.py build RelayTest.test_whole_file_mismatch_can_be_retried_after_restart
bash scripts/demo.sh build
```

**Discuss a tradeoff.** Per-chunk durability can add one storage sync and commit per ACK. Larger chunks amortize that cost, while a smaller chunk limits the amount of work redone if it never commits. The benchmark shows why a latency-only adaptive rule can shrink when shrinking is unhelpful.

## Scope to state clearly

The tested system is an IPv4 loopback upload engine for a single trusted namespace. It uses one worker per active connection, a bounded accepted-socket queue, and serialized storage. Power-cut durability, multi-tenant operation, WAN throughput and production-scale concurrency were outside the measured scope. The CI workflow is ready for a future GitHub run.
