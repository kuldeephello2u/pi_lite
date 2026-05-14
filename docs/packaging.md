# Packaging Pi Lite

This document describes local packaging steps for the Pi Lite release candidate.

## Prerequisites

- Rust stable toolchain
- Python 3.11+
- Node.js 20+
- npm
- VS Code extension packaging tool:

```bash
npm install -g @vscode/vsce
```

## Validate Before Packaging

Run the release smoke test from the repository root:

```bash
bash scripts/smoke_release.sh
```

Required release checks:

```bash
python3 scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python3 -m pytest tests/test_topology_scanner.py
cd vscode_extension && npm ci && npm run compile
```

## Build Rust Substrate

```bash
cargo build --manifest-path rust_core/Cargo.toml --workspace --release
```

The startup script prefers the release substrate binary when it is newer than the debug binary.

## Package VS Code Extension

```bash
cd vscode_extension
npm ci
npm run compile
vsce package
```

This should produce a `.vsix` file in `vscode_extension/`.

## Install VSIX Locally

```bash
code --install-extension vscode_extension/pi-lite-*.vsix
```

## Runtime Smoke Test

Start Pi Lite against a real repository:

```bash
bash pi_lite_start.sh --root /path/to/repo
```

Confirm:

- Substrate socket: `~/.pi_lite/active_rpc.sock`
- MCP bridge: `http://localhost:8000/sse`
- Telemetry dashboard: `http://localhost:8765`
- VS Code command: `PI Lite: Open X-ray Dashboard`

## Release Tagging

Tag only after CI and local release smoke tests pass.

```bash
git tag v0.1.0-rc1
git push origin v0.1.0-rc1
```

## Advisory Boundary Reminder

Release artifacts must preserve Pi Lite's product boundary:

- no save blocking
- no gated actions
- no policy enforcement
- no autonomous editing
- no agent scoring authority

Pi Lite reveals structural truth. The IDE agent decides how to act.
