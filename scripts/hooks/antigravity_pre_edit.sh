#!/usr/bin/env bash
# --- Pi-Lite: Antigravity Pre-Edit Hook ---
# Accept target file path(s) as arguments, collect context, and record telemetry.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PI_LITE_HOME="$(cd "$SCRIPT_DIR/../.." && pwd)"
CLI_PATH="$PI_LITE_HOME/scripts/pi-lite-cli"
SOCKET_PATH="${PI_LITE_SOCKET_PATH:-$HOME/.pi_lite/active.sock}"

# Active workspace/repo root fallback
WORKSPACE_ROOT="${PI_LITE_ROOT:-$PWD}"

echo "🔄 [Pi-Lite Pre-Edit Hook] Starting pre-edit telemetry scan..."

# Check if socket and CLI are available
socket_active=false
if [[ -f "$CLI_PATH" && -S "$SOCKET_PATH" ]]; then
  socket_active=true
else
  echo "⚠️ [Pi-Lite] Active substrate socket not found at $SOCKET_PATH. Proceeding in offline mode..."
fi

# Run inspect_file and analyze_impact if socket is active and arguments are provided
if [ "$#" -gt 0 ]; then
  for file in "$@"; do
    # Check if this file is mapped to any business concepts
    python3 -c "
import sys
sys.path.insert(0, '$PI_LITE_HOME')
from mcp_server.business_logic_registry import BusinessLogicRegistry
registry = BusinessLogicRegistry('$WORKSPACE_ROOT')
concepts = registry.get_affected_concepts('$file')
if concepts:
    print('======================================================================')
    print('💡 [Pi-Lite] Business Logic Context for:', '$file')
    for c in concepts:
        print(f'   • {c[\"title\"]} ({c[\"risk\"].upper()} Risk) - Status: {c[\"status\"]}')
        print(f'     Description: {c[\"description\"]}')
        if c[\"invariants\"]:
            print(f'     Invariants: ' + ', '.join(c[\"invariants\"]))
        if c[\"required_checks\"]:
            print(f'     Required Checks: ' + ', '.join(c[\"required_checks\"]))
    print('======================================================================')
" 2>/dev/null || true

    if [ "$socket_active" = true ] && [ -f "$file" ]; then
      echo "🔍 [Pi-Lite] Inspecting file: $file"
      python3 "$CLI_PATH" inspect_file "{\"path\": \"$file\"}" >/dev/null 2>&1 || true
      
      # Extract possible symbols or base name to analyze impact
      basename=$(basename "$file" .py)
      basename=$(basename "$basename" .dart)
      echo "📊 [Pi-Lite] Running impact analysis for candidate symbol: $basename"
      python3 "$CLI_PATH" analyze_impact "{\"symbol\": \"$basename\"}" >/dev/null 2>&1 || true
    fi
  done
fi

# Record telemetry event: pre_edit_context_collected
if [ "$socket_active" = true ]; then
  # Format parameters for record_outcome
  # Use default or parsed task_id / session_id if present in env
  TASK_ID="${PI_LITE_TASK_ID:-pre_edit_task}"
  SESSION_ID="${PI_LITE_SESSION_ID:-pre_edit_session}"
  INTENT="${PI_LITE_INTENT:-collect_pre_edit_context}"
  
  echo "📡 [Pi-Lite] Recording telemetry event: pre_edit_context_collected"
  python3 "$CLI_PATH" record_outcome "{\"event\": \"pre_edit_context_collected\", \"agent\": \"antigravity\", \"task_id\": \"$TASK_ID\", \"session_id\": \"$SESSION_ID\", \"intent\": \"$INTENT\", \"success\": true}" >/dev/null 2>&1 || true
fi

echo "✅ [Pi-Lite Pre-Edit Hook] Pre-edit context collection completed successfully."
exit 0
