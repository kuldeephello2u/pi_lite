# Known Limitations

Pi Lite is currently a deterministic advisory X-ray substrate. These limitations describe expected behavior and should not be treated as release blockers unless they affect the target deployment.

## Advisory Scope

- Pi Lite does not plan edits, apply patches, approve work, block saves, or enforce policy.
- Risk values are structural signals for humans and IDE agents, not authorization decisions.
- Outcome telemetry is observational only and must not automatically alter graph semantics or runtime behavior.

## Language And Parser Coverage

The Rust indexer currently targets common structural extraction for:

- Rust
- Python
- JavaScript
- TypeScript
- Go

Extraction quality varies by language and coding style. Unsupported language files may still appear in topology scans if they are config or contract files.

## Impact Analysis

- Impact traversal is bounded by depth, node count, expansion count, and cache version.
- Results are deterministic for the same graph version and input.
- File attribution depends on indexed file-to-symbol mappings.
- Dynamic language features, reflection, dependency injection, and runtime-discovered calls may not be fully represented.

## Service Topology

- Topology extraction is regex-based and intentionally bounded.
- It detects common route, topic, proto, Docker, Compose, and Kubernetes patterns.
- It may miss custom frameworks, generated routing tables, dynamic topic names, or non-standard deployment formats.
- Service inference is path-based and may need future project-specific hints.

## Runtime Compatibility

- DirectSocket is the preferred hot path when available.
- WebSocket bridge paths remain useful for handshake and compatibility flows.
- IDE compatibility methods such as `perceive`, `evaluate`, `simulate`, and `set_branch` are advisory-only.

## Dashboard Telemetry

- The telemetry dashboard reads logs and reports from `.pi_lite` and runtime output.
- It is not an operations controller.
- Missing data generally means a component has not emitted that telemetry yet.

## Release Validation

Use the release smoke test before tagging:

```bash
bash scripts/smoke_release.sh
```

A release should not be tagged if Rust tests, Python checks, architecture invariants, or VS Code extension compilation fail in the target release environment.
