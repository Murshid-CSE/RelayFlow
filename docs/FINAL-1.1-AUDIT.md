# RelayFlow 1.1 final audit

## Findings

| Area | Finding | Fix and evidence |
|---|---|---|
| Public link | The original web image returned 404 for a homepage with a referral query string. | Static GET routes now match the path component. The HTTP smoke test opens the homepage with a referral parameter. |
| HTTP request completeness | The original web image accepted a short request body as a successful synthetic transfer when it still parsed as JSON. | The handler checks the received length against Content-Length before processing JSON. A raw socket fixture reproduces the old 200 response and now expects 400. |
| Report validation | The browser accepted inconsistent recovery metrics if the individual fields were present and the digest looked valid. | The browser checks peak payload bounds, restart checkpoint and resubmission arithmetic, and the final verification event. A browser check demonstrates rejection of contradictory recovery data. |
| UI state and terminology | Browsers can restore a previous scenario and window selection on reload. Payload submissions include data that may have been discarded with the connection. | The initial caption follows the actual restored selection. The report labels payload submissions and explains why committed chunks may still be waiting for an ACK. Clipboard failures provide visible feedback. |
| Ordered ACK handling | The native client already checks that the ACK matches the head of the queue. This had no independent wrong-pending-ACK regression in 1.1. | A Python TLS fixture sends the ACK of the second pending range first. The client rejects the session without issuing FINISH or reporting completion. |
| Scenario coverage | Earlier web CI exercised three window/scenario combinations. | CTest now includes the runner tests for all 12 scenario/window combinations. The HTTP smoke tests also verify an independently computed expected synthetic digest. |

The native protocol and storage implementation passed the existing failure and integrity regressions. The published 1.1 benchmark inputs, executable source, and measured results are unchanged. A separate consistency check compared all 24 JSON entries with their CSV rows, checked the pending-window limits, and verified all eight restart byte-count equations.

## Verification

- Release and ASan/UBSan builds passed all four CTest targets, including the TCP echo, 12 GoogleTest cases, 16 Python wire integration cases and the two runner test methods, which cover all 12 combinations and invalid selections.
- The shell demo recovered a 6 MiB file after server death and compared the source and destination byte for byte.
- All three HTTP smoke test methods passed in Docker with 0.1 CPU and 512 MiB of memory, including the referral URL and truncated-request cases.
- A headless Chrome test exercised the real local container at mobile width 360 px and desktop width 1365 px. It completed a window-8 restart, checked its 448 KiB resubmission and expected hash, rejected inconsistent report data, and completed a window-1 transfer. Neither viewport had horizontal overflow.

[Release CTest log](evidence/final-1.1-release-ctest.txt) · [Sanitizer CTest log](evidence/final-1.1-sanitizer-ctest.txt) · [Verified demo screenshot](evidence/final-1.1-demo.png)

## Portfolio evidence

See the [resume bullets and five-minute demo](DEMO.md), [14 pipelining viva questions and whiteboard exercise](PIPELINING-VIVA.md), [100 core questions](INTERVIEW.md), and [benchmark results](../benchmarks/PIPELINING.md).

This is a controlled Linux loopback demo. The engineering claims cover process crashes, verified checkpoints, and artificial link delay. Hardware power loss, long-haul throughput, and production-scale concurrent workloads require separate experiments. Public availability depends on the free hosting service.
