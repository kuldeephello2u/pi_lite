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
  dashboard/server.py \
  dashboard/summary.py \
  dashboard/outcome.py \
  dashboard/export_bundle.py

echo "\n[4/5] Rust-native topology ownership"
if grep -R "mcp_server.topology_scanner\|from mcp_server import topology_scanner\|scan_service_topology" mcp_server dashboard tests scripts --exclude-dir=__pycache__ --exclude=smoke_release.sh; then
  echo "Python topology scanner reference found in runtime/test paths. Topology must be Rust-owned."
  exit 1
else
  echo "No Python topology scanner runtime references found."
fi

echo "\n[5/5] VS Code extension compile"
if command -v npm >/dev/null 2>&1; then
  (cd vscode_extension && npm ci && npm run compile)
else
  echo "npm not available; skipping extension compile. Run this on a Node-enabled machine before release."
fi

echo "\nSmoke test complete. Review skipped checks before tagging a release."
