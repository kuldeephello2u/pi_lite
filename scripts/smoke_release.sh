#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "== Pi Lite release smoke test =="
echo "Root: $ROOT_DIR"

echo "\n[1/5] Advisory architecture invariants"
python3 scripts/check_architecture_invariants.py

echo "\n[2/5] Rust workspace"
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace

echo "\n[3/5] Python syntax"
python3 -m py_compile \
  mcp_server/server.py \
  mcp_server/topology_scanner.py \
  dashboard/server.py \
  dashboard/summary.py \
  dashboard/outcome.py \
  dashboard/export_bundle.py

echo "\n[4/5] Topology scanner tests"
if python3 -m pytest --version >/dev/null 2>&1; then
  python3 -m pytest tests/test_topology_scanner.py
else
  echo "pytest not available; skipping topology pytest suite. Install pytest for full release validation."
fi

echo "\n[5/5] VS Code extension compile"
if command -v npm >/dev/null 2>&1; then
  (cd vscode_extension && npm ci && npm run compile)
else
  echo "npm not available; skipping extension compile. Run this on a Node-enabled machine before release."
fi

echo "\nSmoke test complete. Review skipped checks before tagging a release."
