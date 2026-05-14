# Pi Lite Release Readiness Checklist

Use this checklist before tagging or distributing a Pi Lite build.

## Architecture Boundary

- [ ] Pi Lite remains a deterministic advisory X-ray provider.
- [ ] No save blocking, gated actions, or policy enforcement are present.
- [ ] MCP tools return advisory insight, not edit authority.
- [ ] Standalone dashboard remains read-only telemetry.
- [ ] Architecture invariants pass:

```bash
python3 scripts/check_architecture_invariants.py
```

## Build And Test

- [ ] Rust workspace checks pass:

```bash
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
```

- [ ] Python syntax checks pass:

```bash
python3 -m py_compile \
  mcp_server/server.py \
  mcp_server/topology_scanner.py \
  dashboard/server.py \
  dashboard/summary.py \
  dashboard/outcome.py \
  dashboard/export_bundle.py
```

- [ ] Topology scanner tests pass:

```bash
python3 -m pytest tests/test_topology_scanner.py
```

- [ ] VS Code extension compiles:

```bash
cd vscode_extension
npm ci
npm run compile
```

- [ ] Full local smoke test completes:

```bash
bash scripts/smoke_release.sh
```

## Runtime Smoke Test

- [ ] Build the Rust substrate if needed:

```bash
cargo build --workspace
```

- [ ] Start Pi Lite against a target repository:

```bash
bash pi_lite_start.sh --root /path/to/repo
```

- [ ] Confirm substrate socket is live:

```text
/tmp/pi_lite_xray.sock
~/.pi_lite/active_rpc.sock
```

- [ ] Confirm MCP bridge is reachable:

```text
http://localhost:8000/sse
```

- [ ] Confirm telemetry dashboard opens:

```text
http://localhost:8765
```

## MCP Contract Validation

Verify these tools return the standard envelope:

- [ ] `inspect_file`
- [ ] `analyze_impact`
- [ ] `trace_dependencies`
- [ ] `status`
- [ ] `check_architecture`
- [ ] `scan_topology`
- [ ] `trace_service_flow`

Required envelope fields:

```json
{
  "summary": "",
  "insight": {},
  "data": {},
  "actions": [],
  "meta": {}
}
```

## Dashboard Validation

- [ ] VS Code X-ray dashboard opens.
- [ ] Graph node and edge counts render.
- [ ] Service count renders.
- [ ] Route/topic counts render.
- [ ] Per-service HTTP/RPC/topic/deployment counts render.
- [ ] Architecture signals render.
- [ ] Dashboard refreshes without console errors.
- [ ] Standalone telemetry dashboard shows topology data.
- [ ] Export bundle still works.

## Release Packaging

- [ ] Version reviewed in `vscode_extension/package.json`.
- [ ] README quickstart is accurate.
- [ ] Known limitations are updated.
- [ ] CI is green on `main`.
- [ ] Tag is created only after all required checks pass.

Suggested tag format:

```bash
git tag v0.1.0
git push origin v0.1.0
```
