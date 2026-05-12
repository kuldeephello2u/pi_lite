# Cleanup Report

This pass focused on removing technical-debt artifacts and aligning the repo with the fast deterministic X-ray direction.

## Removed

- Python bytecode/cache directories (`__pycache__`, `*.pyc`).
- Root-level one-off debug files and ad-hoc repro scripts.
- Scratch/prototype directories that were not part of the product path.
- Mock/test repositories embedded inside the runtime tree.
- Legacy dashboard/cockpit artifacts tied to old runtime-philosophy terminology.
- Old constitution/pressure dashboard documents that conflicted with the X-ray product boundary.
- Versioned experimental Rust scripts that were not part of the stable build/check path.

## Reorganized / Renamed

- `mcp_server/core/intelligence/` -> `mcp_server/core/xray/`.
- `IntelligenceQueryEngine` -> `XrayQueryEngine`.
- `IntelligenceBroadcaster` -> `XrayBroadcaster`.
- `docs/constitution.md` -> `docs/core_invariants.md`.
- `mcp_server/handlers/governance.py` -> `mcp_server/handlers/policy.py`.
- Rust graph-engine `cognitive.rs` -> `xray.rs` with terminology updated toward deterministic X-ray semantics.

## Preserved

- Incremental indexing path.
- Graph/query modules.
- MCP server surface.
- VS Code extension source.
- Unit/integration test directories.
- Budget and X-ray architecture scaffolding from the previous pass.

## Notes

The Rust core still contains deeper legacy policy/integrity modules because fully deleting them would require a larger compile-verified refactor. I renamed and removed the safest high-signal debt without intentionally breaking the public project structure.
