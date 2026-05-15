# Pi Lite Agent Rules

These rules apply to AI agents working in this repository.

## Prime Directive

Pi Lite is an advisory X-ray substrate. It reveals codebase structure; it does not control editing behavior.

Never add:

- save blocking
- policy enforcement gates
- autonomous edit authority
- fake telemetry
- Python production topology fallback

## Required Workflow

1. Identify whether the task targets Pi Lite itself or a separate repository being analyzed by Pi Lite.
2. Preserve the public MCP tool surface unless the user explicitly asks for an API change.
3. Prefer small commits with explicit messages.
4. Run or request validation after changes.
5. Update `AGENTS.md`, `docs/directory_map.md`, and release notes whenever ownership or entry points change.

## Runtime Ownership

- Rust owns production analysis, graph state, topology, cache state, and DirectSocket RPC.
- Python owns MCP registration, advisory envelopes, dashboard serving, and bridge recovery.
- VS Code owns UI/client integration only.
- Dashboard owns read-only visualization only.

## Forbidden Shortcuts

- Do not recreate `mcp_server/topology_scanner.py`.
- Do not put Python utilities inside `rust_core/` unless they are explicitly Rust-build support and documented.
- Do not use console logging in production extension hot paths.
- Do not leave placeholder/mocked values in production telemetry.
- Do not claim validation passed without providing the command and result.

## If Unsure

Add an ambiguity note to `AGENTS.md` or `docs/technical_debt_changelog.md`. Do not guess behavior for public APIs, serialized fields, or runtime ownership.
