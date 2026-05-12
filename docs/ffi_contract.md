# Pi Lite FFI Contract: Rust X-Ray Core to Python MCP Host

This document defines the boundary between the Rust `pi_core_lite` engine and the Python MCP host.

The Rust side owns high-speed graph xray. The Python side owns lifecycle, MCP registration, response shaping, and lightweight observability.

## Boundary Policy

1. **No Partial Returns**
   Any error during data construction must become a typed error. Partial dictionaries are forbidden.

2. **Panic Shield**
   FFI entry points must catch panics and return a `PyRuntimeError`.

3. **Type Stability**
   Public fields must keep stable types. For example, counts remain integers and confidence values remain floats.

4. **No Option Leakage**
   `Option<T>` must become a default value or a typed error before reaching Python.

5. **Read-Only Query Semantics**
   X-ray query functions may update internal caches or metrics, but must not modify source files.

## Bridge Signatures

### `PyEngine`

#### `new(root: Option<str>) -> PyEngine`

Initialize the graph engine.

- Validation: `root` must be a valid directory if provided.

#### `index_directory(path: str) -> PyResult<None>`

Index a directory into the graph.

- Validation: `path` must be non-empty and must exist.

#### `index_file(path: str) -> PyResult<None>`

Index or refresh one file.

- Validation: `path` must be non-empty and must exist.

#### `simulate_change(files: dict[str, str]) -> PyResult<Decision>`

Predict consequences of proposed file changes.

- Validation: `files` must not be empty.
- Invariant: same graph version plus same input yields equivalent output.

#### `analyze_impact(symbol_id: str) -> PyResult<str>`

Return a JSON string describing impact for a symbol.

- Validation: `symbol_id` must not be empty.
- Invariant: returns structured impact data suitable for the MCP response envelope.

#### `analyze_impact_v2(symbol_id: str) -> PyResult<str>`

Return the newer impact representation.

- Validation: `symbol_id` must not be empty.
- Invariant: callers may cache by `symbol_id` plus graph version.

#### `get_trace(symbol_id: str, max_depth: int) -> PyResult<list[str]>`

Return bounded dependency paths from a symbol.

- Validation: `symbol_id` must not be empty.
- Invariant: traversal is bounded by `max_depth`.

#### `record_fix(entry: PyFixEntry) -> PyResult<None>`

Record a historical fix for suggestion recall.

- This is a feedback/observability path, not a core X-ray query.
- Validation: `entry.id` and `entry.symbol_id` must not be empty.

### `WalCore`

#### `new(wal_path: str) -> WalCore`

Initialize the Rust WAL core from an existing WAL path.

- Validation: existing records must replay as a valid hash chain.
- Compatibility: replay accepts both the zero genesis hash and the legacy SHA256-empty genesis hash.

#### `process_batch_json(entries_json: list[str], timestamp: float) -> PyResult<list[str]>`

Return authoritative JSONL records for a batch of unhashed entry objects.

- Rust owns sequence assignment, canonical JSON hashing, CRC generation, previous-hash linkage, and checkpoint insertion.
- Canonical byte rules are defined in `docs/wal_contract.md`.
- Python may still own queueing and disk flushing during the migration phase.

#### `append_batch_json_durable(entries_json: list[str], timestamp: float, force_fsync: bool) -> PyResult<list[str]>`

Append authoritative JSONL records directly from Rust.

- Rust owns batch construction, append writes, flush, and optional file `fsync`.
- If the WAL file is created by the append, Rust also syncs the parent directory.
- State advances only after the append call succeeds.
- During migration, Python enables this path with `PI_LITE_RUST_WAL_IO=1`.

#### `append_batch_json_durable_rotating(entries_json: list[str], timestamp: float, force_fsync: bool, max_file_size: int) -> PyResult<list[str]>`

Append through the Rust durable path, rotating WAL segments first when the active file is at or above `max_file_size`.

- Rotation renames `wal.4` through `wal.1`, moves the active WAL to `wal.1`, and syncs the parent directory.
- Hash continuity is preserved across segments.

#### `verify_segments_json() -> str`

Return a JSON verification report across rotated WAL segments plus the active WAL.

- Segments are replayed from oldest to newest, then the active WAL.
- Includes the same fields as `verify_json()`.

#### `replay() -> PyResult<None>`

Replay the WAL file and refresh the in-memory sequence/hash state.

#### `get_next_seq() -> int`

Return the next sequence id owned by Rust WAL state.

#### `get_rolling_hash() -> str`

Return the current chain tip hash.

#### `verify_json() -> str`

Return a JSON verification report without mutating WAL state.

- Includes `ok`, `error`, `valid_lines`, `valid_bytes`, `next_seq`, `rolling_hash`, and `genesis_hash`.
- Callers may use `valid_bytes` to truncate a corrupt tail during startup recovery.

### `PyFixEntry`

- `id`: `str`
- `symbol_id`: `str`
- `problem_pattern`: `str`
- `fix_summary`: `str`
- `files_changed`: `list[str]`
- `embedding`: `list[float]`
- `timestamp`: `int`
- `success`: `bool`
- `suggested_diff`: `Optional[str]`
- `suggested_patch`: `Optional[str]`

## Error Logging

All FFI contract violations are logged to stderr:

```text
[FFI_CONTRACT_VIOLATION] method={method} reason={reason} field={field}
```

## Error Mapping

- Rust `anyhow::Error` -> `PyRuntimeError`
- validation failure -> `PyValueError`
- panic -> `PyRuntimeError`
- malformed serialized output -> `PyRuntimeError`
