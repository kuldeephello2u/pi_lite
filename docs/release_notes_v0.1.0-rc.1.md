# Pi Lite v0.1.0-rc.1 Release Notes

Pi Lite v0.1.0-rc.1 is the first release candidate for the deterministic advisory codebase X-ray substrate.

## Release Theme

Pi Lite provides fast, structured codebase truth to IDE agents. It does not plan edits, apply patches, block saves, or enforce policy.

```text
Pi Lite      -> codebase X-ray signals
IDE agent    -> planning, editing, decisions, verification
```

## Highlights

- Advisory-only architecture boundary.
- Rust deterministic graph/index/query substrate.
- Canonical MCP tool surface with standard advisory envelopes.
- DirectSocket hot-path transport for local IDE integration.
- VS Code X-ray dashboard for graph, topology, risk, and architecture signals.
- Standalone read-only telemetry dashboard.
- Deterministic impact traversal with transitive dependents and stable ordering.
- Deterministic service topology extraction for routes, RPCs, topics, and deployments.
- CI and architecture invariant guardrails.
- Release smoke-test workflow.

## Canonical MCP Tools

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`

## Runtime Compatibility Methods

- `initialize`
- `perceive`
- `evaluate`
- `simulate`
- `set_branch`
- `record_outcome`
- `shutdown`

These methods are compatibility/runtime paths and remain advisory or lifecycle-only.

## Validation

Before tagging this release, run:

```bash
bash scripts/smoke_release.sh
```

Then verify the VS Code extension on a Node-enabled machine:

```bash
cd vscode_extension
npm ci
npm run compile
```

## Known Limitations

See `docs/known_limitations.md`.

Important limitations:

- topology extraction is regex-based and bounded
- dynamic language/runtime behavior may not be fully represented
- service inference is currently path-based
- risk scores are advisory structural signals, not authorization decisions

## Upgrade Notes

This release removes legacy enforcement and cognitive-runtime terminology. Any downstream integration should use the advisory X-ray terminology and canonical MCP tools documented in `docs/mcp_contracts.md`.
