# Pi Lite Optimized X-Ray Build Notes

This ZIP applies the fast X-ray direction discussed in the architecture review.

## Implemented changes

- Added `docs/xray_architecture.md` to define the deterministic X-ray substrate boundary.
- Added `pi_lite.budget.yaml` with default query, memory, and storage budgets.
- Added Rust query-budget scaffolding in `rust_core/src/engine/query/budget.rs`.
- Updated `QueryPlanner::trace_bfs` to use bounded traversal through `QueryBudget`.
- Added budget-stop metadata to `TracedPath` so callers can distinguish “not found” from “stopped by limit”.
- Updated README to point to X-ray architecture constraints.
- Fixed `mcp_server/requirements.txt` by removing invalid `sqlite3` dependency and adding missing runtime dependencies detected from imports.
- Removed committed runtime/cache artifacts: WAL files, lock files, lease files, `nohup.out`, tail logs, and the malformed hidden file.
- Updated `.gitignore` to prevent those artifacts from being committed again.

## Architecture direction now encoded

Pi Lite core should remain:

- deterministic
- bounded
- low-RAM
- topology-aware
- query-budgeted
- recoverable as a cache

Heuristic xray should live outside the substrate.

## Validation performed

- Python files were bytecode-compiled with `python3 -m compileall`.
- Rust validation could not be completed in this environment because `cargo` is not installed.

## Follow-up work recommended

1. Run `cargo check` and `cargo test` locally.
2. Thread `QueryBudget` through all graph traversal/impact APIs, not just `QueryPlanner::trace_bfs`.
3. Convert path/symbol storage to interned IDs.
4. Implement HOT/WARM/COLD graph tiers behind `GraphCache`.
5. Rename or quarantine legacy policy/xray modules so they cannot mutate core graph truth.
