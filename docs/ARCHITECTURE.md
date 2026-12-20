# Architecture

## Connections and ownership

```mermaid
flowchart TB
    CLI[Client CLI] --> Source[Read-only source descriptor]
    CLI --> Sender[Session and retry loop]
    Sender --> Window[Bounded pending ranges]
    Window --> ClientTLS[OpenSSL channel]
    ClientTLS <-->|TCP on 127.0.0.1| ServerTLS[OpenSSL channel]
    Acceptor[Accept loop] --> Pool[Bounded waiting sockets]
    Pool --> ServerTLS
    ServerTLS --> Lease[One session per transfer ID]
    Lease --> Store[Serialized checkpoint operations]
    Store --> SQL[(SQLite transfer ledger)]
    Store --> Stage[Staging file]
    Stage --> Final[Final basename]
```

The server accepts sockets into a bounded FIFO. Each worker handles one session at a time. It owns the descriptor and borrows it to OpenSSL. Shutdown closes the listener and queue, interrupts active socket I/O, then joins workers. A storage operation already in progress can finish before the join returns.

One session owns a transfer lease at a time. Storage operations use a single mutex around disk and database operations, so distinct client threads can overlap network I/O and TLS while persistence is serialized. The approach keeps the ordering visible in code. A slow disk or a large rehash can dominate server responsiveness. Connection workers and frame deadlines bound the impact of stalled senders, but many authorized busy sessions can still use all workers.

## Transfer state

A client computes its source hash and sends metadata. The server reserves the basename, returns sorted verified checkpoints and accepts disjoint byte ranges in any order. The client converts those ranges into missing spans. It fills a queue with pending ranges until its chunk or payload limit is reached and reads an ACK to open a slot. Each queue entry holds a range and submission time. After a disconnect the next connection builds a new queue from STATE. The 16 KiB alignment rule lets an upload change chunk size without overwriting saved bytes.

FINISH checks full coverage and the whole-file hash. SQLite and the filesystem participate in an ordered sequence with explicit restart handling. The published filename appears atomically through hard linking within the same filesystem.

## Tradeoffs and boundaries

| Design choice | Operational effect |
|---|---|
| 1–8 outstanding chunks and a 4 MiB payload cap | A wider window overlaps ACK round trips. More submitted data can need retransmission after a disconnect. |
| Durable ACK per chunk | Improves the recoverable checkpoint frequency. Increases sync overhead for small chunks. |
| Range ledger | Records out-of-order verified bytes precisely. Snapshot cost grows with the number of ranges. STATE has a roughly 6 MiB cap. |
| Whole-file hashes | Checks end-to-end identity. Costs a streaming source pass and a receiver pass. Resumes also verify checkpoint contents. |
| Loopback mutual TLS | Supports authorized workstations and lab clients. All trusted client certs share the same namespace. Certificate rotation is manual. |
| Adaptive chunk sizing | Uses elapsed time through durable ACK. Under pipelining this can also include waiting behind earlier chunks. The window limit stays fixed. |
| Quotas and local ownership | Caps accepted logical file sizes and reservations. Filesystem free-space exhaustion can still occur. Operators manage expired or abandoned lab state. |

The file transfer direction is client upload. The system has no directory synchronization, user accounts, downloads, multi-disk failover, or automatic garbage collection. Integrity and confidentiality rely on OpenSSL and its configured trust store. Root paths and their parent directories must be operator controlled. Trusted users must hold the source file stable for the duration of an upload.

See the [framing and recovery sequence](PROTOCOL.md) and [durability model](STORAGE.md). TCP semantics come from the transport specification. [RFC 9293](https://www.rfc-editor.org/rfc/rfc9293.html)

## Why an application checkpoint exists

TCP delivers an ordered, reliable stream for a live connection. TCP splits and coalesces writes, so the receiver must parse frame boundaries itself. A TCP ACK confirms receipt by the remote TCP stack. The receiver process could still die before parsing a complete message, writing its bytes or committing the checkpoint. A new connection has its own transport sequence numbers. A RelayFlow transfer ID and verified ledger survive across connections.
