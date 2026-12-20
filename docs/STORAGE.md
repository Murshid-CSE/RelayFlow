# SQLite schema and file durability

The output root must be owned by the server user and have no write permissions for group or others. The server creates a private `.relayflow` directory. An advisory exclusive flock on `.relayflow/lock` prevents another RelayFlow server from using the same storage concurrently.

```sql
CREATE TABLE transfers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL CHECK(size >= 0),
    complete INTEGER NOT NULL DEFAULT 0 CHECK(complete IN (0,1))
);
CREATE TABLE chunks (
    id TEXT NOT NULL REFERENCES transfers(id),
    offset INTEGER NOT NULL CHECK(offset >= 0),
    length INTEGER NOT NULL CHECK(length > 0),
    digest TEXT NOT NULL,
    PRIMARY KEY(id, offset)
);
```

`id` is lowercase hex SHA-256 of the encoded BEGIN metadata. `digest` records the expected chunk SHA-256 as lowercase hex. The store derives staging names as `<id>.part`. Each checkpoint row covers a half-open byte range. The primary key serves ordered reads and the overlap lookup. File size, completeness, alignment, transfer limits and range overlaps also have application checks.

SQLite uses foreign keys, WAL, and synchronous FULL. Startup verifies that SQLite actually selected WAL mode. Each successful insert is committed by SQLite. For incomplete transfers, BEGIN reads the staged ranges, verifies their digests, and removes invalid rows before advertising STATE. A completed transfer rechecks the published file. Access to SQLite and staging file operations is serialized within the server. [SQLite journal mode documentation](https://sqlite.org/pragma.html#pragma_journal_mode)

## Crash windows

| Crash point | Recovery |
|---|---|
| After metadata reservation, before stage creation | BEGIN recreates the private staging file. |
| Mid-frame | TCP/TLS parsing fails before Store receives the truncated DATA. |
| After write or file sync, before SQLite insert commits | The range remains unverified in SQLite. The client retransmits it and the server overwrites those offsets. |
| After commit, before ACK arrives | The next BEGIN advertises the verified bytes. The sender can skip them. |
| After clearing an invalid stage, before deleting its checkpoint rows | BEGIN finds that the saved ranges have no corresponding staged bytes and removes the stale rows. |
| After publishing the hard link, before setting complete | The staging path and final path refer to the same inode. FINISH verifies the bytes and completes the ordered publication again. |
| After setting complete, before staging name removal or DONE | BEGIN verifies the final file and cleans the staged name. FINISH can return the same digest again. |

The published basename is created with `linkat`, which refuses to overwrite an existing entry. The server syncs the output directory before marking completion. If the final path exists in the narrow publish-before-commit window, it must be the stage inode. The stage entry is removed only after the completed state has committed. Staging and final files stay on one filesystem and publication preserves permissions.

If all ranges are present but their assembled contents disagree with the declared file hash, FINISH clears only unpublished staging contents and checkpoints. The server fails the invocation and keeps the name reservation. If a destination entry already exists, the server preserves it and reports the mismatch for the operator to investigate.

Inspect a local lab after the server stops.

```bash
sqlite3 -header -column .lab/out/.relayflow/state.sqlite3 \
  'SELECT name,size,complete,COUNT(offset) AS chunks FROM transfers LEFT JOIN chunks USING(id) GROUP BY id;'
sqlite3 .lab/out/.relayflow/state.sqlite3 'PRAGMA integrity_check;'
```

Do not move only the main SQLite file while WAL activity is possible. Preserve the output root as a unit. The process-crash tests exercise the application ordering. Power-cut behavior also depends on the filesystem, device cache and SQLite VFS. [SQLite atomic commit](https://www.sqlite.org/atomiccommit.html) · [Linux fsync and fdatasync](https://man7.org/linux/man-pages/man2/fsync.2.html)
