# Installation and troubleshooting

## Ubuntu WSL2

From an elevated Windows terminal, install an Ubuntu distribution if needed and select your Linux username during its first start.

```powershell
wsl --list --verbose
wsl --install -d Ubuntu-24.04
```

Install dependencies and build from the README. Use a folder in the Linux home directory for source, inputs, and outputs. A checkout on `/mnt/c` can behave differently for POSIX permissions, hard links, sync, and SQLite. In VS Code, open the Linux directory from Ubuntu with `code .` and the WSL extension. In Docker, keep the demo files inside the container or use a Linux volume.

## Manual two-terminal lab

In a Linux shell at the repository root, create lab data and disposable certificates.

```bash
mkdir -m 700 -p .lab/in .lab/out
bash scripts/certs.sh .lab/certs
dd if=/dev/urandom of=.lab/in/test.bin bs=1M count=8 status=none
./build/relay-server --root .lab/out --certs .lab/certs --port 9443 --workers 4 --queue 16
```

In another terminal, run the client.

```bash
./build/relay-client --root .lab/in --certs .lab/certs --port 9443 --file test.bin --chunk 65536 --window 4
cmp .lab/in/test.bin .lab/out/test.bin
```

For recovery, interrupt the client once a progress event appears. Rerun the same command. Use the same input contents and basename. The next `resume` event reports verified bytes. To test server restart, use the automated demo and observe that the output stays absent until publication.

The client emits newline-delimited JSON progress and errors on stderr and one completion object on stdout. The progress fields `verified`, `remaining`, `chunk` and `speed_Bps` report total verified bytes, remaining bytes, current chunk size and average bytes acknowledged per second in this invocation. Use `--help` on either binary for options. The timeout applies per handshake and per frame. Retry count defaults to four retries after the initial attempt.

`--window 1` is the default. Larger values up to 8 let DATA fill a bounded window before each ACK. The `queued` and `progress` events show the outstanding chunk and payload counts. Completion reports their peaks across the invocation. Use a fresh output directory for each throughput trial so a prior checkpoint does not change the amount sent.

## Troubleshooting

| Symptom | Check |
|---|---|
| CMake rejects Windows | Configure from Ubuntu WSL2 or the Linux container. |
| CMake cannot find OpenSSL, SQLite or GoogleTest | Install the corresponding `-dev` packages. Use `-DBUILD_TESTING=OFF` if you need only the two binaries. |
| TLS validation error | Prefer a freshly generated cert directory from the script. Confirm the client and server trust the same CA and the certs are still valid. |
| Could not listen | Select another unused loopback port for both processes. `ss -ltn` shows listening TCP sockets. |
| No connection from the Windows host | Run both binaries within the same Linux network namespace. The Docker demo intentionally uses container loopback with no published ports. |
| Could not open or sync database | Use a local Linux filesystem, check folder ownership and write access, and confirm free space. |
| Lock on checkpoint directory | Stop the other RelayFlow process using this output root. The lock releases automatically on process exit. |
| Name reserved or destination exists | Use the original bytes for resumed uploads. To send changed content, choose a new basename or a fresh output directory. |
| Slow receiver or worker queue full | Brief stalls can recover through backoff. Check server logs and adjust concurrency, queue and deadlines for your lab. |
| Whole-file hash mismatch | Confirm the source is stable. If the server cleared unpublished checkpoints, rerun with the original name and contents. If the error reports a visible output file, inspect the existing file and keep it intact. Use a fresh name for changed source contents. |
| Disk full | Keep the output root intact, free space on the filesystem, and rerun the client. The server only advertises committed, verified ranges. |
| Want a clean experiment | Create a new input, output, and certificate directory. Retain any output you want to keep before removing a lab. |

Certificate generation requires a new directory. The script issues certificates valid for 14 days. Keep the private keys local. If the certificates expire, generate a new directory and use it on both sides. Changing certificates for a local lab does not change the content-based transfer ID.
