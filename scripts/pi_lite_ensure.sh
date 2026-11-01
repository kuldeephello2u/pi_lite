#!/bin/bash
# --- Pi Lite: Generic Ensure Launcher (Phase B0) ---
set -e

# Dynamically resolve script location and Pi Lite home directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PI_LITE_HOME="$(cd "$SCRIPT_DIR/.." && pwd)"

ROOT=""
TIMEOUT=60
PRIME=1

show_help() {
    echo "Usage: $0 --root <path> [--timeout <seconds>] [--no-prime] [--help]"
    echo ""
    echo "Options:"
    echo "  --root <path>       Absolute or relative path to the target project repository"
    echo "  --timeout <secs>    Maximum wait time for readiness in seconds (default: 60)"
    echo "  --no-prime          Skip automated topology pre-priming"
    echo "  --help              Display this help menu"
}

# Parse command line options
while [[ $# -gt 0 ]]; do
    case $1 in
        --root)
            ROOT="$2"
            shift 2
            ;;
        --timeout)
            TIMEOUT="$2"
            shift 2
            ;;
        --no-prime)
            PRIME=0
            shift
            ;;
        --help)
            show_help
            exit 0
            ;;
        *)
            echo "❌ Unknown option: $1"
            show_help
            exit 1
            ;;
    esac
done

# Ensure logs directory exists
mkdir -p "$PI_LITE_HOME/logs"

# Validate ROOT argument
if [[ -z "$ROOT" ]]; then
    echo "❌ Error: --root <path> argument is required."
    show_help
    exit 1
fi

if [[ ! -d "$ROOT" ]]; then
    echo "❌ Error: Directory does not exist: $ROOT"
    exit 1
fi

# Convert to absolute path
ROOT="$(realpath "$ROOT")"

check_health() {
    # 1. Check lock file
    local lock_path="$ROOT/.pi_lite/substrate.lock"
    if [[ ! -f "$lock_path" ]]; then
        return 1
    fi
    local lock_pid
    if grep -q '"pid"' "$lock_path" 2>/dev/null; then
        lock_pid=$(grep -o '"pid"[[:space:]]*:[[:space:]]*[0-9]*' "$lock_path" | cut -d: -f2 | tr -d ' ' || true)
    else
        lock_pid=$(tr -cd '0-9' < "$lock_path" || true)
    fi
    if [[ -z "$lock_pid" ]]; then
        return 1
    fi
    # Check if process is alive
    if ! kill -0 "$lock_pid" 2>/dev/null; then
        return 1
    fi

    # 2. Check dashboard readiness API
    local dashboard_port="${PI_LITE_DASHBOARD_PORT:-8766}"
    local readiness_json
    if ! readiness_json=$(curl -fsS --max-time 3 "http://127.0.0.1:${dashboard_port}/api/topology-readiness" 2>/dev/null); then
        return 1
    fi

    # Verify it is ready
    local is_ready
    is_ready=$(echo "$readiness_json" | grep -o '"ready"[[:space:]]*:[[:space:]]*true' || true)
    if [[ -z "$is_ready" ]]; then
        return 1
    fi

    # Verify same root is active (best-effort validation of status report path)
    local report_path
    report_path=$(echo "$readiness_json" | grep -o '"status_report"[[:space:]]*:[[:space:]]*"[^"]*"' | cut -d'"' -f4 || true)
    if [[ -n "$report_path" && "$report_path" != "$ROOT/.pi_lite/reports/latest_status.json" ]]; then
        return 1
    fi

    # 3. RPC status probe check is skipped in CBM architecture as Unix socket substrate is removed.

    # 4. Check MCP Bridge is bound on port 8000.
    # This is the most critical check — the substrate and dashboard can be
    # alive while the bridge is crashed, leaving all MCP tool calls broken.
    if ! ss -tlnp 2>/dev/null | grep -q ':8000'; then
        return 1
    fi

    return 0
}

echo "🔍 Checking Pi Lite health for root: $ROOT..."
if check_health; then
    echo "✅ Pi Lite is already running and healthy for this root!"
    local dashboard_port="${PI_LITE_DASHBOARD_PORT:-8766}"
    echo "========================================="
    echo "PI_LITE_READY=1"
    echo "DASHBOARD=http://localhost:${dashboard_port}"
    echo "ROOT=$ROOT"
    echo "========================================="
    exit 0
fi

echo "⚠️ Pi Lite is offline, unhealthy, or configured for a different root. Re-launching..."

# Build start args
START_ARGS=("--root" "$ROOT" "--stop-existing")
if [[ "$PRIME" -eq 1 ]]; then
    START_ARGS+=("--prime-topology")
fi

# Run in a detached session/process group to survive agent process group cleanups
cd "$PI_LITE_HOME"
if command -v setsid >/dev/null 2>&1; then
    echo "ℹ️  Launching Pi Lite in detached session using setsid..."
    setsid bash pi_lite_start.sh "${START_ARGS[@]}" > "/tmp/substrate_dashboard.log" 2>&1 &
else
    echo "⚠️  setsid not found. Falling back to nohup launch..."
    nohup bash pi_lite_start.sh "${START_ARGS[@]}" > "/tmp/substrate_dashboard.log" 2>&1 &
fi

echo "⏳ Waiting for Pi Lite services to become ready (timeout: ${TIMEOUT}s)..."
START_TIME=$(date +%s)
END_TIME=$((START_TIME + TIMEOUT))
IS_READY=0

while [[ $(date +%s) -lt $END_TIME ]]; do
    if check_health; then
        IS_READY=1
        break
    fi
    sleep 2
done

if [[ "$IS_READY" -eq 1 ]]; then
    local dashboard_port="${PI_LITE_DASHBOARD_PORT:-8766}"
    echo "========================================="
    echo "PI_LITE_READY=1"
    echo "DASHBOARD=http://localhost:${dashboard_port}"
    echo "ROOT=$ROOT"
    echo "========================================="
    exit 0
else
    echo "❌ Error: Timeout waiting for Pi Lite to become ready!"
    echo "------------------ Last 80 lines of substrate_dashboard.log ------------------"
    tail -n 80 "/tmp/substrate_dashboard.log" 2>/dev/null || true
    echo "----------------------------------------------------------------------------"
    exit 1
fi
