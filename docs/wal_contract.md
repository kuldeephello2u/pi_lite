# WAL Contract

The transaction WAL is Pi Lite's continuity ledger. Rust owns record construction and replay validation. Python may queue, flush, and orchestrate records during the migration phase, but it must not reinterpret the hash-chain rules.

## Record Format

Each WAL record is one UTF-8 JSON object followed by `\n`.

Required authority fields added by Rust:

- `seq_id`: monotonically increasing unsigned integer.
- `timestamp`: caller-provided numeric timestamp.
- `v`: record format version, currently `1`.
- `prev_hash`: hex SHA256 chain tip before this record.
- `hash`: hex SHA256 of `prev_hash || canonical_record_bytes`.
- `crc`: first 12 hex characters of SHA256 over `canonical_record_bytes`.

`canonical_record_bytes` means the record object after inserting `seq_id`, `timestamp`, `v`, and `prev_hash`, but before inserting `hash` and `crc`.

## Canonical JSON

Canonical JSON is part of the forensic contract:

- Encoding is UTF-8.
- Objects are serialized with lexicographically sorted keys.
- No insignificant whitespace is emitted.
- Strings use JSON escaping rules.
- Booleans and null use JSON lowercase forms.
- Integers must round-trip as JSON integers.
- Floating point values must be finite JSON numbers. NaN and infinity are invalid for WAL authority records.

Python compatibility form:

```python
json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
```

Rust compatibility form:

```rust
serde_json::to_vec(&value)
```

Rust must receive entry JSON that already follows the compatibility form until Rust owns the whole caller-side object conversion path.

## Genesis Hash

New Rust-generated WALs start from the zero genesis hash:

```text
0000000000000000000000000000000000000000000000000000000000000000
```

Replay also accepts the legacy Python genesis hash, SHA256 over empty bytes, for historical continuity.

## Checkpoints

After every 1000 authority records, Rust inserts a checkpoint record:

- `type`: `WAL_CHECKPOINT`
- `seq_id`: next sequence id
- `timestamp`: same batch timestamp
- `checkpoint_hash`: chain tip before the checkpoint
- `status`: `FINALIZED`
- `prev_hash`: chain tip before the checkpoint
- `hash` and `crc`: computed by the same record rules

## Replay

Replay validates records in order:

1. Parse one JSON object per line.
2. Remove `hash` and `crc`.
3. Verify `prev_hash` equals the expected chain tip.
4. Verify `crc` if present.
5. Recompute and verify `hash`.
6. Advance `next_seq` to `seq_id + 1`.

Replay reports the last valid prefix as:

- `valid_lines`
- `valid_bytes`
- `next_seq`
- `rolling_hash`
- `error`

Startup recovery may truncate the WAL to `valid_bytes` when replay detects a corrupt tail.

## Authority Phases

Phase 1:

- Rust owns canonical truth construction and replay validation.
- Python owns queueing, flush scheduling, compaction triggers, and recovery callbacks.

Phase 2:

- Rust owns append, fsync, rotation, replay, truncation, and compaction authority.
- Python owns orchestration and health reporting.
- During migration, Rust-owned append/fsync can be enabled with `PI_LITE_RUST_WAL_IO=1`.
- The opt-in path writes the full prepared batch from Rust and calls `fsync` before returning.
- When the WAL file is created by Rust, the parent directory is also synced after file `fsync`.
- The opt-in Rust path rotates the active WAL before append when it reaches the configured file-size limit.
- Segment replay validates `wal.5` through `wal.1` from oldest to newest, then the active WAL, preserving hash continuity across files.

Phase 3:

- Rust owns the isolated continuity runtime.
- Python acts as a cognition client layer.
