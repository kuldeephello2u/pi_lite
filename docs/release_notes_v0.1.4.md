# Pi Lite v0.1.4 Release Notes

Theme: higher topology accuracy, faster active-development rescans, payload-safe observability, and safer agent runtime lifecycle.

## Summary

v0.1.4 makes Pi Lite more useful for real full-stack repositories such as `option-chain-app` by improving schema visibility, WebSocket protocol visibility, client/server route fidelity, per-file fact tracking, incremental topology updates, and dashboard/runtime safety.

This release keeps the v0.1.x boundary intact:

```text
Rust substrate -> production graph, topology, schema, route, cache, and RPC truth
Python bridge  -> MCP/dashboard wrapper and operational recovery only
Dashboard      -> read-only observability and reports
Antigravity    -> planning, editing, validation, and outcome reporting
```

## Highlights

### FastAPI/Pydantic schema extraction

The Rust topology engine now extracts Pydantic model shapes and route-schema hints.

New topology fields:

```text
api_schemas
route_schemas
```

These expose structural evidence such as request/response model names and model fields for agent planning.

### WebSocket message protocol extraction

Pi Lite now detects deterministic WebSocket receive/send signals and common message-type literals.

New topology field:

```text
websocket_messages
```

This makes WebSocket endpoints such as `/ws/chain` more useful for frontend/backend impact review.

### Per-file topology facts

The new `file_facts` structure groups topology signals by owning file:

- HTTP routes
- API schemas
- route schemas
- WebSocket messages
- client calls
- RPCs
- topics
- deployments

This is the foundation for incremental topology updates and precise file-level diagnostics.

### Client/server role disambiguation

Frontend files no longer emit server `http_routes`.

Client extensions such as Dart, TypeScript, JavaScript, JSX, and TSX emit `client_calls` only. Server routes remain owned by server-capable files such as Python/FastAPI and Go.

This removes frontend ghost routes and improves route-link fidelity.

### Incremental file-fact topology cache

The topology cache can now reuse unchanged file facts, rescan changed/new files, purge deleted file facts, and rebuild global topology from cached per-file facts.

This improves active-development response time after single-file edits while preserving deterministic output.

### Cross-file config constant resolution

Pi Lite now resolves common client API constants across files, including class-qualified config values such as:

```dart
class ApiConfig {
  static const lotSizesEndpoint = "/api/lot-sizes";
}
```

When used in service files, these constants can now resolve into client calls and route links.

### Multi-line client call extraction

Pi Lite now detects bounded multi-line client calls, including Dart/Dio and TypeScript/fetch patterns:

```dart
await dio.get(
  ApiConfig.lotSizesEndpoint,
  queryParameters: {'symbol': symbol},
);
```

```ts
fetch(
  `${ADMIN}/logs`,
  { method: 'POST' }
);
```

The scanner remains deterministic and bounded; it does not guess across arbitrary large code regions.

### Dashboard payload control

`/api/summary` now excludes full `file_facts` by default while preserving `file_facts_count`.

Deep inspection remains available through:

```text
/api/summary?include_file_facts=true
/api/file-facts
/api/file-facts?service=backend
/api/file-facts?path=admin_service.dart
```

This keeps dashboard refreshes fast for larger repositories.

### Topology readiness hardening

The dashboard now distinguishes lifecycle states explicitly:

```text
ready
not_scanned
empty
error
```

`/api/summary` includes:

```text
topology_ready
topology_state
topology_readiness
```

A dedicated endpoint is also available:

```text
/api/topology-readiness
```

This prevents agents from misreading `files_scanned: 0` as a scanner failure when topology has not been requested yet.

### Runtime lifecycle hardening

Startup and diagnostics now include:

- stale `substrate.lock` recovery
- startup Unix-socket RPC readiness probe
- canonical `scripts/rpc_probe.py` with JSON-RPC `id`
- optional `--prime-topology` startup flag
- optional `--stop-existing` startup flag
- MCP bridge retry loop for substrate connection
- `status` RPC alias for health checks

## Validation Focus

Before tagging v0.1.4, run:

```bash
bash -n pi_lite_start.sh
bash -n scripts/reboot_bridge.sh
python -m py_compile scripts/rpc_probe.py mcp_server/rpc_client.py mcp_server/server.py dashboard/summary.py dashboard/server.py scripts/effectiveness_report.py scripts/benchmark_topology_rpc.py
cargo fmt --manifest-path rust_core/Cargo.toml
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python scripts/check_architecture_invariants.py
bash scripts/smoke_release.sh
cd vscode_extension && npm ci && npm run compile
```

Against `option-chain-app`, verify:

- Pydantic schemas are detected.
- Route schemas are detected.
- WebSocket messages are detected.
- Frontend file facts have zero server `http_routes`.
- Client calls and route links remain populated.
- Cross-file config constants resolve where present.
- Multi-line client calls resolve where present.
- `file_facts_count == files_scanned`.
- `/api/summary` excludes full `file_facts` by default.
- `/api/file-facts` returns per-file facts.
- `/api/topology-readiness` transitions from not-scanned/empty to ready after scan.
- `--prime-topology` starts the dashboard in a ready topology state.
- stale `substrate.lock` is recovered automatically.

## Performance Expectation

v0.1.4 is optimized for active agent workflows:

- cold scans still perform full repository discovery and extraction
- no-edit warm scans should reuse cache paths
- single-file edits should use incremental file-fact updates
- dashboard summaries should avoid the full `file_facts` payload unless explicitly requested

Exact latency depends on repository size, disk cache, and whether shared client constants changed. Shared config changes can invalidate dependent client file facts intentionally.

## Known Limitations

- The topology engine remains structural, not a full language type checker.
- Cross-file constant resolution is deterministic and conservative; it does not execute code or infer runtime values.
- Multi-line extraction is bounded to avoid unsafe guessing.
- A transient first-call MCP EOF can still occur in some environments, but startup lifecycle and diagnostics are now significantly clearer.

## Constraints Preserved

- No Python production topology fallback.
- No public MCP tool renames.
- No save-blocking or enforcement logic.
- No autonomous editing authority.
- No dashboard-owned analysis.
- Rust remains the production source of structural truth.

## Advisory Interpretation

Pi Lite reports deterministic structural evidence. It helps agents plan, verify impact, and avoid hallucinated architecture assumptions. It does not prove runtime behavior, authentication correctness, business logic correctness, or deployment correctness.