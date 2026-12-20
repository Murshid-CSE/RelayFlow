# RelayFlow wire protocol v1

The upload client connects to 127.0.0.1 on the selected TCP port. TLS 1.3 authenticates both peers using a local CA. The client expects the DNS identity localhost and the server expects relay-client. All authorized clients share one lab namespace. One TCP connection carries one upload session, which may continue a previous session.

## Framing

Integers are unsigned, most significant byte first. Each frame starts with a 12-byte header.

| Offset | Bytes | Meaning |
|---:|---:|---|
| 0 | 4 | ASCII RLF1 |
| 4 | 1 | Version 1 |
| 5 | 1 | Type in the table below |
| 6 | 2 | Reserved, both zero |
| 8 | 4 | Number of payload bytes following this header |

| Type | Direction | Body |
|---|---|---|
| 1 BEGIN | Client → server | File size u64, SHA-256 digest (32 raw bytes), then 1–128 ASCII basename bytes without terminator |
| 2 STATE | Server → client | Transfer ID (32 raw bytes), then zero or more verified (offset u64, length u32) pairs in ascending offset order |
| 3 DATA | Client → server | Offset u64, SHA-256 digest of this chunk, then 1–1,048,576 bytes |
| 4 ACK | Server → client | Offset u64, length u32 of that verified range |
| 5 FINISH | Client → server | Empty |
| 6 DONE | Server → client | Verified whole-file SHA-256 digest |
| 7 ERROR | Server → client | 1–512 bytes of diagnostic text, then close |

A zero-length FINISH has the header `52 4c 46 31 01 05 00 00 00 00 00 00`. The decoder enforces each type's length before allocating the body. STATE is bounded by 32 + 12 × 524,288 bytes, even for an 8 GiB file with 16 KiB chunks. A sender must use only one BEGIN per session. Unexpected frame types abort the session.

## Identity and ranges

The ID is SHA-256 over the exact BEGIN body. It is reproducible across runs. A changed name, size or hash produces a different ID. It provides identity, while the TLS certificate provides authorization. Names begin with an ASCII letter or digit. Remaining characters are letters, digits, dots, underscores or hyphens. A basename already reserved by different content is a conflict.

A chunk begins on a 16 KiB boundary. Its length is a positive multiple of 16 KiB unless it ends at EOF. The size limit is 8 GiB. A zero-byte file goes directly from STATE to FINISH. Overlapping records are invalid. An exact duplicate with matching bytes is acknowledged again. The server accepts disjoint ranges in any order. RelayFlow sends missing ranges in ascending order. Changing the chunk size or window between sessions is supported.

## Sending window

RelayFlow 1.1 keeps the v1 wire format. A client can send several DATA frames before reading an ACK. The receiver still validates, syncs and commits each chunk in arrival order and returns its existing offset-and-length ACK. The client matches each ACK to the oldest pending range. It drains the queue before sending FINISH.

`--window` limits pending chunks to 1–8 and defaults to 1. The client also limits outstanding payload to 4 MiB. This measures DATA payload awaiting a matched application ACK. It excludes frame headers, reusable read buffers, TLS overhead and kernel buffers. A reconnect discards the pending queue and sends only gaps from the new STATE, even if some of the prior ACKs never arrived.

## Recovery

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    participant F as Filesystem
    participant D as SQLite
    C->>S: TLS handshake and BEGIN
    S->>D: Look up transfer
    S->>F: Verify saved chunks
    S-->>C: STATE
    C->>S: DATA at offset zero
    C->>S: Next DATA when the window allows
    S->>F: Verify, write and sync
    S->>D: Commit verified range
    S--xC: ACK lost during disconnect
    C->>S: Reconnect, authenticate, repeat BEGIN
    S-->>C: STATE includes offset zero
    loop Until all missing ranges are acknowledged
        C->>S: DATA when there is room in the window
        S-->>C: ACK for the oldest pending range
    end
    C->>S: FINISH
    S->>F: Verify full hash and publish
    S->>D: Mark complete
    S-->>C: DONE with full digest
```

A TCP acknowledgement covers bytes received by the peer's TCP stack. It says nothing about application parsing, database commits or a completed file. Here ACK follows the data sync and SQLite commit. DONE follows verification and publication. A lost DONE is handled by another BEGIN and FINISH. The failure model covers process exit and restart on a functioning Linux filesystem with working sync primitives. Storage loss, a compromised host or a malicious trusted client require other controls.

A whole-file mismatch can occur even when each DATA message has a valid chunk hash. When the destination is still unpublished, the receiver resets the stage and clears the range ledger. It returns ERROR. A new invocation with the original name and bytes can upload the file again with the same transfer ID.

A session timeout covers one handshake or one frame including repeated partial operations. The sender reconnects on transport failures with capped exponential backoff. Certificate, protocol, naming, integrity and filesystem failures need investigation. Expensive hashing or very slow disks can also cause timeouts. Increase the deadline when testing very large inputs.
