# Final Verification Report

This report captures the Phase 5 verification state for Pi Lite after `v0.1.0-rc.1` stabilization work.

## Verification Scope

Checked areas:

- Rust substrate entry points and module index files
- Python MCP server, RPC client, topology scanner, and dashboard summary path
- VS Code extension command and transport surface
- release scripts and smoke-test workflow
- agent context files
- documentation and runtime environment configuration

## Import And Entry-Point Resolution

Expected validation commands:

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m pytest tests/test_topology_scanner.py
cd vscode_extension && npm ci && npm run compile
```

The project intentionally uses these entry points:

- `rust_core/src/main/mod.rs` as the `pi_server` binary path from `rust_core/Cargo.toml`
- `mcp_server/server.py` as the canonical MCP tool surface
- `vscode_extension/src/extension.ts` as VS Code activation
- `dashboard/server.py` as standalone telemetry dashboard entry

## Circular Dependency Risk

Current circular dependency risk: **LOW**

Known intentional cross-layer dependency:

- `dashboard/summary.py` imports `mcp_server.topology_scanner`

This is acceptable because the topology scanner is an edge-layer utility shared by MCP and dashboard code. It is not Rust graph truth.

## Unused Export Risk

Current unused export risk: **LOW to MEDIUM**

Some Rust modules intentionally re-export substrate contracts from `mod.rs` files for API convenience. Do not remove re-exports without running the full Rust workspace and checking downstream imports.

## Secret Scan

Current secret risk: **LOW**

No committed API-key/token/password patterns were found in the verification scan. `.env.example` contains placeholder values only.

## Environment Configuration

`.env.example` now documents the runtime environment knobs:

- `PI_LITE_ROOT`
- `MCP_TRANSPORT`
- `PI_LITE_SOCKET`
- `RUST_LOG`

Startup still works without `.env` because `pi_lite_start.sh` provides defaults and accepts `--root`.

## AGENTS.md Accuracy

`AGENTS.md` matches the current structure:

- `rust_core/`
- `pi_shared/`
- `mcp_server/`
- `vscode_extension/`
- `dashboard/`
- `scripts/`
- `tests/`
- `docs/`

It also correctly identifies canonical MCP tools and DirectSocket compatibility methods.

## Remaining Ambiguities

| Ambiguity | Risk | Note |
|---|---:|---|
| DirectSocket compatibility methods return smaller payloads than canonical MCP envelopes | Medium | Documented in `AGENTS.md` and `docs/runtime_method_matrix.md`. |
| `set_branch` observes branch context but does not persist branch graph semantics | Low | Response now includes `persisted: false`. |
| `perceive` / `evaluate` are compatibility signals, not deep structural analysis | Low | Responses now mark `compatibility_only: true`. |
| Topology scanner is regex-based and path-inferred | Low | Documented in known limitations. |
| Rust binary entry path is unconventional | Low | Documented in `AGENTS.md` and directory map. |

## Final Hallucination Risk Score

**LOW**

Reason: the codebase now has explicit agent context, stable MCP contracts, architecture invariant checks, sanitized telemetry, release docs, environment examples, and clear warnings for compatibility-only paths.
