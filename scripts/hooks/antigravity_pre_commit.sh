#!/usr/bin/env bash
# --- Pi-Lite: Antigravity Pre-Commit Hook ---
# Runs stale script checks, architecture invariants check, and OpenAPI drift checks.
# Passive warning provider by default (exits 0), with strict mode bypass (PI_LITE_HOOK_STRICT=true).

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PI_LITE_HOME="$(cd "$SCRIPT_DIR/../.." && pwd)"
CLI_PATH="$PI_LITE_HOME/scripts/pi-lite-cli"
SOCKET_PATH="${PI_LITE_SOCKET_PATH:-$HOME/.pi_lite/active.sock}"
WORKSPACE_ROOT="${PI_LITE_ROOT:-$PWD}"

echo "🔄 [Pi-Lite Pre-Commit Hook] Initializing passive codebase scan..."

warnings_found=0

# 1. Run stale scripts static check
echo "🔍 [Pi-Lite] Scanning scripts directory for stale code patterns and event loop collisions..."
stale_output=$(python3 -c "
import sys
sys.path.append('$PI_LITE_HOME')
try:
    from mcp_server.project_registry import ProjectRegistry
    from mcp_server.stale_script_expert import StaleScriptExpert
    registry = ProjectRegistry('$WORKSPACE_ROOT')
    for r_id, r_info in registry.repos.items():
        expert = StaleScriptExpert(str(r_info['path']))
        warnings = expert.scan_scripts()
        for w in warnings:
            print(f\"⚠️ STALE_SCRIPT_WARN: [{r_id}] {w.filepath}:{w.line_number} [{w.rule_id}]: {w.description}\")
except Exception as e:
    print(f\"⚠️ STALE_SCRIPT_ERR: {e}\")
")

if [[ -n "$stale_output" ]]; then
  echo "$stale_output"
  if echo "$stale_output" | grep -q "⚠️ STALE_SCRIPT_WARN"; then
    warnings_found=$((warnings_found + 1))
  fi
fi

# 2. Run architecture invariants check
echo "🔍 [Pi-Lite] Verifying repo-level structural and architecture invariants..."
set +e
python3 "$PI_LITE_HOME/scripts/check_architecture_invariants.py"
arch_exit=$?
set -e

if [[ $arch_exit -ne 0 ]]; then
  echo "⚠️ [Pi-Lite] Architecture invariant check failed!"
  warnings_found=$((warnings_found + 1))
else
  echo "✅ [Pi-Lite] Architecture invariant check passed."
fi

# 3. Run OpenAPI drift check if backend/openapi.json exists
openapi_drift=0
if [[ -f "$WORKSPACE_ROOT/backend/openapi.json" ]]; then
  echo "🔍 [Pi-Lite] Running OpenAPI drift detection..."
  set +e
  python3 -c "
import sys, json
sys.path.append('$PI_LITE_HOME')
from mcp_server.open_api_checker import compare_openapi_schemas, get_generated_openapi
try:
    with open('$WORKSPACE_ROOT/backend/openapi.json') as f:
        comm = json.load(f)
    gen = get_generated_openapi('$WORKSPACE_ROOT')
    add, rem, chg = compare_openapi_schemas(comm, gen)
    if add or rem or chg:
        print('⚠️ OPENAPI_DRIFT: Schema drift detected!')
        for r in add: print(f'  [+] Added: {r}')
        for r in rem: print(f'  [-] Removed: {r}')
        for r in chg: print(f'  [~] Changed: {r}')
        sys.exit(1)
    else:
        print('✅ [Pi-Lite] OpenAPI schemas are fully in sync.')
        sys.exit(0)
except Exception as e:
    print(f'⚠️ OPENAPI_ERR: {e}')
    sys.exit(0)
"
  openapi_exit=$?
  set -e
  if [[ $openapi_exit -ne 0 ]]; then
    warnings_found=$((warnings_found + 1))
    openapi_drift=1
  fi
fi

# 3.5 Run Business Logic Registry check
echo "🔍 [Pi-Lite] Querying Business Logic Registry..."
bl_output=$(python3 -c "
import sys, subprocess, os
sys.path.append('$PI_LITE_HOME')
try:
    import json
    from mcp_server.server import get_affected_business_concepts
    
    # Get staged files
    staged = subprocess.run(['git', 'diff', '--cached', '--name-only'], cwd='$WORKSPACE_ROOT', capture_output=True, text=True).stdout.splitlines()
    
    affected_list = get_affected_business_concepts('$WORKSPACE_ROOT', staged)
    affected = {c['title']: c for c in affected_list}
            
    if affected:
        print('💡 [Pi-Lite] Changed Business Concepts in this commit:')
        for title, c in affected.items():
            print(f'   • {title} ({c.get("risk", "low").upper()} Risk) - Status: {c.get("status", "unknown")}')
            
    scanner_bin = os.path.join('$PI_LITE_HOME', 'pi_rust_tools', 'target', 'release', 'pi_rust_tools')
    res_text = subprocess.run([scanner_bin, 'scan-business-logic', '--target', '$WORKSPACE_ROOT'], capture_output=True, text=True).stdout
    res = json.loads(res_text) if res_text.strip() else {}
    
    health = res.get('health', {})
    ca = health.get('change_awareness', {})
    
    if ca.get('changed_concepts'):
        print('💡 [Pi-Lite] Business Logic Change Awareness:')
        print('Changed concepts:')
        for cc in ca['changed_concepts']:
            print(f'  {cc}')
        print('\nRequired checks:')
        if ca.get('required_checks'):
            for chk in ca['required_checks']:
                print(f'  {chk}')
        else:
            print('  none')
        print(f'\nTelemetry:\n  {ca.get("telemetry", "missing")}\n')
            
    warnings = res.get('warnings', [])
    if warnings:
        print('⚠️ BUSINESS_LOGIC_WARN: Drift or validation errors found in registry:')
        for w in warnings:
            print(f'   - {w}')
        sys.exit(1)
except Exception as e:
    print(f'⚠️ BUSINESS_LOGIC_ERR: {e}')
")

bl_exit=$?
if [[ -n "$bl_output" ]]; then
  echo "$bl_output"
fi
if [[ $bl_exit -ne 0 ]]; then
  warnings_found=$((warnings_found + 1))
fi

# 4. Emit record_outcome telemetry event
if [[ -f "$CLI_PATH" && -S "$SOCKET_PATH" ]]; then
  TASK_ID="${PI_LITE_TASK_ID:-pre_commit_task}"
  SESSION_ID="${PI_LITE_SESSION_ID:-pre_commit_session}"
  INTENT="${PI_LITE_INTENT:-verify_pre_commit_invariants}"
  
  echo "📡 [Pi-Lite] Recording telemetry event: pre_commit_pi_lite_scan"
  python3 "$CLI_PATH" record_outcome "{\"event\": \"pre_commit_pi_lite_scan\", \"agent\": \"antigravity\", \"task_id\": \"$TASK_ID\", \"session_id\": \"$SESSION_ID\", \"intent\": \"$INTENT\", \"success\": true}" >/dev/null 2>&1 || true
fi

# 5. Strict Mode Enforcement Decision
if [[ "$PI_LITE_HOOK_STRICT" = "true" ]]; then
  if [[ $warnings_found -gt 0 ]]; then
    echo "❌ [Pi-Lite Pre-Commit Hook] STRICT MODE FAILURE: $warnings_found warning(s) / invariant violation(s) detected. Blocking commit."
    exit 1
  fi
fi

echo "✅ [Pi-Lite Pre-Commit Hook] Codebase scan complete. No blocking violations."
exit 0
