# Technical Debt Cleanup Changelog

This file records cleanup decisions made for agent safety. It is intentionally separate from product release notes.

## 2026-05-15 — Agent-safe cleanup pass

### Phase 1 — Audit

- Added `docs/technical_debt_audit.md`.
- Prioritized noisy extension logging, optional tooling ownership ambiguity, release metadata validation, and hallucination risks.
- Approved no file deletions during audit because optional tools need local call-site proof before removal.

### Phase 2 — Directory restructure

- Kept the existing feature/layer layout because it already separates Rust substrate, Python MCP bridge, dashboard, VS Code extension, shared contracts, scripts, docs, and optional certifications.
- Updated `docs/directory_map.md` with explicit ownership, script inventory, max-depth guidance, and a non-restructure decision.
- Avoided broad moves to prevent breaking Cargo, dashboard imports, extension imports, GitHub Actions, and startup workflows.

### Phase 3 — Legacy/dead-code cleanup

- Removed noisy `console.log` output from `vscode_extension/src/controllers/xraySignalController.ts`.
- Preserved advisory diagnostics for meaningful signal failures.
- Deferred broader logging refactors in `mcpClient.ts` until a dedicated extension logger wrapper is introduced.

### Phase 4 — AI agent context files

- Confirmed `AGENTS.md` and `CLAUDE.md` exist and define advisory boundaries, runtime ownership, do-not-touch zones, and verification commands.
- Added module-purpose comments to Python package index files:
  - `mcp_server/__init__.py`
  - `dashboard/__init__.py`

## Pending follow-up

- Validate all changes locally with smoke, Rust, Python, and extension compile.
- Consider a small extension logger wrapper to replace remaining direct console calls in `mcpClient.ts`.
- Do not delete optional scripts or `certifications/` without listing call sites and confirming zero production, CI, doc, and test references.
