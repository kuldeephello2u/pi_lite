# Antigravity Rules For Pi Lite

Pi Lite is the X-ray substrate. Antigravity is the reasoning and editing agent.

## Required Behavior

- Use Pi Lite outputs as advisory context only.
- Verify with tests before committing.
- Prefer the canonical MCP tools for structural questions.
- Preserve deterministic traversal, stable ordering, and bounded query behavior.
- Keep dashboards read-only.
- Keep missing telemetry missing; do not invent outcome data.

## Forbidden Behavior

Do not add or restore:

- save blocking
- policy enforcement
- gated actions
- autonomous editing authority inside Pi Lite
- ROI/regret/scoring systems
- fake usage/outcome telemetry
- MCP tool renames before `v0.1.0` stable

## Before Committing

Run at minimum:

```bash
python scripts/check_architecture_invariants.py
```

For Rust changes:

```bash
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
```

For Python changes:

```bash
python -m py_compile mcp_server/server.py mcp_server/topology_scanner.py dashboard/server.py dashboard/summary.py
python -m pytest tests/test_topology_scanner.py
```

For extension changes:

```bash
cd vscode_extension
npm ci
npm run compile
```

## Stable Branch Discipline

Between `v0.1.0-rc.1` and `v0.1.0`, only make:

- bug fixes
- packaging fixes
- documentation corrections
- CI/smoke-test fixes
- real RC feedback fixes

Do not introduce new architecture before stable.
