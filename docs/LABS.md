# Wireshark, GDB and sanitizer labs

Use only your local loopback interfaces and generated files.

## Wireshark lab

1. Start the manual two-terminal lab from the setup guide on port 9443.
2. Capture on the Linux loopback interface with Wireshark or `tcpdump -i lo -w relayflow.pcap 'tcp port 9443'`. WSL2 users can capture inside Ubuntu and then open the capture file in Windows Wireshark. A Windows physical adapter will generally miss WSL2 loopback.
3. Use the display filter `tcp.port == 9443`. Identify SYN, SYN-ACK and ACK. Use `tcp.stream eq N` to isolate a connection. If Wireshark fails to dissect TLS on the custom port, try **Decode As → TLS**.
4. Identify ClientHello and ServerHello. TLS encrypts subsequent data. Use the client JSON and server log timestamps or event order to associate the stream with a transfer. Neither an encrypted record nor a TCP segment directly identifies a RelayFlow chunk.
5. Compare runs with `--chunk 16384` and `--chunk 262144`. Inspect packet counts, timing and length distributions, then compare the number of application ACKs in the client events.
6. Start a slow upload with `--pause-ms 50`, interrupt it, and restart the same upload. Observe two TCP streams within the capture. Show the same transfer ID in both client logs and explain why TCP sequence numbers do not survive reconnection.
7. Confirm that the last received TCP ACK alone cannot tell you whether the result exists in the output directory. Compare a partial run to the success event and check the digest after a completed run.

For a plaintext framing exercise, run the in-process `first_tcp` echo sample and identify its one-byte exchange. RelayFlow itself keeps TLS enabled.

## GDB lab

Install GDB and build with symbols.

```bash
cmake -S . -B build-debug -G Ninja -DCMAKE_BUILD_TYPE=Debug
cmake --build build-debug --parallel 4
gdb --args build-debug/unit_tests --gtest_filter=DiskTest.OutOfOrderDuplicateAndRestart
```

At the GDB prompt:

```text
break relay::Store::put
run
print offset
print data.size()
bt
continue
print offset
continue
```

The first insertion targets offset 16,384, and the next call replays the same two bytes. Set an additional breakpoint on `relay::Store::finish` to observe the incomplete FINISH and the later successful one. Use `info locals` and `next` to follow the order of file sync and SQL insertion. For worker behavior run the server under GDB, connect a client from a second terminal and use `info threads` with `thread apply all bt` to inspect accept, worker and storage stacks. The debugger can pause a connection long enough for a client session deadline to expire.

## Sanitizer lab

```bash
cmake -S . -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=Debug -DRELAY_SANITIZE=ON
cmake --build build-asan --parallel 4
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 \
UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
ctest --test-dir build-asan --output-on-failure
```

AddressSanitizer detects classes of memory errors in exercised code paths. UndefinedBehaviorSanitizer detects selected undefined operations. The crash demo deliberately terminates a process with SIGKILL, so that process cannot produce an end-of-process leak report. Verify normal exit paths as well. Sanitizers do not replace a correctness argument for descriptor lifetime, data races or durability.
