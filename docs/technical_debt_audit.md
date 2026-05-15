# Technical Debt Audit

Date: 2026-05-15

Scope: full Pi Lite repository as visible from GitHub main during the v0.1.2 cleanup cycle.

## Priority 0 — Architecture invariants to preserve

- Rust owns production analysis, graph state, topology scanning, topology cache, and DirectSocket RPC.
- Python owns MCP registration, response envelopes, dashboard serving, and bridge recovery only.
- VS Code extension owns UI/client integration only.
- Dashboard is read-only except for operational bridge reboot.
- No Python production topology fallback may be reintroduced.
- Public MCP tool names must not be renamed without updating every caller, docs, and release notes.
- `pi_shared` structs and enums are public shared contracts. Do not truncate, rename, or simplify them without compiling the entire Rust workspace and updating all consumers.

## Priority 1 — Must fix before release tagging

### P1.1 Shared contract integrity

File:

- `pi_shared/src/lib.rs`

Observed issue:

- Shared contract changes can break many Rust consumers at once, especially parser adapters that rely on `Symbol::new`, `Call`, `CalleeRef`, `InternalIRNode`, `AuthorityState`, and `VerificationState`.

Recommended cleanup:

- Treat `pi_shared` as a public schema boundary.
- Do not replace it with a smaller compatibility stub.
- Validate with `cargo check --manifest-path rust_core/Cargo.toml --workspace` after any change.

Risk:

- High if modified casually; low when treated as stable schema.

### P1.2 Extension debug logging in production client paths

Files:

- `vscode_extension/src/client/mcpClient.ts`
- `vscode_extension/src/controllers/xraySignalController.ts`
- `vscode_extension/src/controllers/signalEventScheduler.ts`

Observed issue:

- Several direct console calls exist in extension runtime paths.
- Some logging is operationally useful, but direct console logging is noisy for agents and harder to control.

Recommended cleanup:

- Replace direct console calls with a small extension logger wrapper that can be silenced or routed through VS Code output channels.
- Preserve warning/error intent where useful.

Risk:

- Medium. It does not break architecture, but can create noisy agent output and false debugging signals.

## Priority 2 — Agent-safety clarity improvements

### P2.1 Optional certification utilities are outside the hot runtime path

Files/directories:

- `certifications/`
- `scripts/verify_optimizations.py`
- `scripts/verify_production.sh`
- `scripts/emit_metrics.py`
- `scripts/benchmark.py`
- `scripts/pi-lite-cli`

Observed issue:

- These files appear to be operational or validation helpers, not runtime substrate/MCP/dashboard code.
- They are not inherently dead, but their ownership is less obvious to agents than core paths.

Recommended cleanup:

- Keep them in place for now; do not delete without call-site proof.
- Document them as optional/non-hot-path tools in `AGENTS.md` and `docs/directory_map.md`.

Risk:

- Medium for hallucination if an agent assumes they are production runtime paths.

### P2.2 Reboot bridge behavior needs explicit do-not-reindex note

Files:

- `scripts/reboot_bridge.sh`
- `mcp_server/server.py`
- `dashboard/server.py`
- `AGENTS.md`

Observed issue:

- Bridge reboot intentionally avoids Rust substrate restart, but this must remain explicit everywhere agents touch it.

Recommended cleanup:

- Keep script and tool names stable.
- Add module-purpose comments and explicit notes where missing.

Risk:

- Low to medium. Misuse could cause an agent to restart more than required.

## Priority 3 — Naming and structure observations

### P3.1 No major directory restructure recommended now

Current top-level grouping is already feature/layer oriented:

- `rust_core/` production analysis substrate
- `mcp_server/` Python MCP edge
- `dashboard/` telemetry UI/API
- `vscode_extension/` IDE integration
- `pi_shared/` shared Rust contracts
- `scripts/` operational tooling
- `docs/` documentation
- `certifications/` optional validation scenarios

Recommended cleanup:

- Avoid broad directory moves in this pass. Moving runtime files would increase risk and require larger import rewrites.
- Add or refresh directory ownership docs instead.

Risk:

- Low if documented; high if agents start moving files without a specific reason.

## Dead/unused code candidates

No file is approved for deletion by this audit alone.

Deletion candidates require all of the following before removal:

1. List all known call sites.
2. Search production paths and tests.
3. Confirm no release docs still reference the file.
4. Run smoke validation after deletion.

Candidate areas that need deeper local validation before deletion:

- `certifications/` optional scenarios.
- older verification scripts not called by `scripts/smoke_release.sh`.

## Debug artifacts

Known direct debug/logging artifacts:

- TypeScript extension console logging in runtime paths.
- Python `print` calls in CLI/scripts/dashboard server paths; most are acceptable operational CLI/server output, not hot-path debug artifacts.

## Naming inconsistencies

- `CLAUDE.md` exists as generic agent rules even though primary IDE is Antigravity. This is acceptable because the user asked for `.cursorrules` or `CLAUDE.md`; however, `ANTIGRAVITY.md` remains the Antigravity-specific rule file.
- `MCPClient` supports both WebSocket bridge fallback and DirectSocket local paths. Naming is acceptable but should not imply bridge ownership of analysis.

## Duplicate logic

- Outcome helper MCP tools intentionally wrap `record_outcome`; this is not duplicate business logic and should stay as ergonomic aliases.
- Dashboard reads logs and Rust reports; this is aggregation, not analysis ownership.

## Misplaced files

- No production file currently requires moving.
- Optional `certifications/` is top-level and should remain documented as non-hot-path.

## Hallucination risks

- Highest risk: agents confusing target repository with Pi Lite repository. Mitigated by `docs/antigravity_workflow.md`, startup path resolution, and `workspace` root handling.
- Medium risk: agents reintroducing Python topology fallback. Mitigated by smoke release grep and docs.
- Medium risk: agents claiming validation without pushing commits. Mitigated by requiring commit SHA validation in workflow.
- Medium risk: agents simplifying `pi_shared` and breaking Rust consumers. Mitigated by this audit and mandatory cargo workspace validation.
- Low risk: compatibility-only `perceive`/`evaluate` responses being mistaken for deep analysis. Mitigated by explicit `compatibility_only` wording.

## Audit decision

Proceed with conservative cleanup:

1. Avoid large directory moves.
2. Clarify ownership through docs and module comments.
3. Remove or replace noisy extension console logging only if validation can be delegated cleanly.
4. Do not delete optional tools without local call-site proof.
5. Do not modify `pi_shared` without full Rust workspace validation.
