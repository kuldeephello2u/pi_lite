#!/bin/bash

# --- Pi Lite: Isolated Boot Sequence (V11 - Lifecycle Hardened) ---
set -e

PI_LITE_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$PWD"
PRIME_TOPOLOGY=0
STOP_EXISTING=0

while [[ $# -gt 0 ]]; do
    case $1 in
        --root)
            PROJECT_ROOT="$2"
            shift 2
            ;;
        --prime-topology)
            PRIME_TOPOLOGY=1
            shift
            ;;
        --stop-existing)
            STOP_EXISTING=1
            shift
            ;;
        *)
            shift
            ;;
    esac
done

PROJECT_ROOT=$(readlink -f "$PROJECT_ROOT")
SUBSTRATE_BIN="$PI_LITE_HOME/rust_core/target/debug/pi_server"
if [ "$PI_LITE_HOME/rust_core/target/release/pi_server" -nt "$SUBSTRATE_BIN" ]; then
    SUBSTRATE_BIN="$PI_LITE_HOME/rust_core/target/release/pi_server"
fi

LOG_DIR="$PI_LITE_HOME/logs"
SOCKET_PATH="/tmp/pi_lite_xray.sock"
CANONICAL_LINK="/tmp/.pi_lite/active_rpc.sock"
LOCK_PATH="$PROJECT_ROOT/.pi_lite/substrate.lock"

mkdir -p "$LOG_DIR"
mkdir -p "/tmp/.pi_lite"
mkdir -p "$PROJECT_ROOT/.pi_lite"

pid_alive() {
    local pid="$1"
    [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

pid_cmd_contains() {
    local pid="$1"
    local needle="$2"
    ps -p "$pid" -o args= 2>/dev/null | grep -q "$needle"
}

stop_pid_gracefully() {
    local pid="$1"
    local label="$2"
    if ! pid_alive "$pid"; then
        return 0
    fi
    echo "   stopping $label PID $pid"
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do
        if ! pid_alive "$pid"; then
            return 0
        fi
        sleep 0.2
    done
    echo "   $label PID $pid is still alive after graceful stop request"
}

recover_stale_lock() {
    if [[ ! -f "$LOCK_PATH" ]]; then
        return 0
    fi
    local lock_pid
    if grep -q '"pid"' "$LOCK_PATH" 2>/dev/null; then
        lock_pid=$(grep -o '"pid"[[:space:]]*:[[:space:]]*[0-9]*' "$LOCK_PATH" | cut -d: -f2 | tr -d ' ' || true)
    else
        lock_pid=$(tr -cd '0-9' < "$LOCK_PATH" || true)
    fi
    if [[ -z "$lock_pid" ]]; then
        echo "🧹 Invalid substrate lock format: $LOCK_PATH (will be overwritten by substrate)"
        return 0
    fi
    if pid_alive "$lock_pid" && pid_cmd_contains "$lock_pid" "pi_server"; then
        if [[ "$STOP_EXISTING" == "1" ]]; then
            echo "🧹 Existing substrate lock points to live PID $lock_pid; stopping because --stop-existing was requested"
            stop_pid_gracefully "$lock_pid" "substrate"
        else
            echo "ℹ️  Existing live substrate detected from lock PID $lock_pid. Reusing if socket is healthy."
        fi
    else
        echo "🧹 Stale substrate lock detected for dead PID: $LOCK_PATH (will be overwritten by substrate)"
    fi
}

wait_for_rpc() {
    local method="$1"
    local timeout_seconds="$2"
    for i in $(seq 1 "$timeout_seconds"); do
        if python3 "$PI_LITE_HOME/scripts/rpc_probe.py" --socket "$SOCKET_PATH" --method "$method" --timeout 2 >/dev/null 2>&1; then
            echo "✅ Substrate RPC ready via $method (${i}s)"
            return 0
        fi
        sleep 1
    done
    return 1
}

echo "🧹 [Phase 1] Preparing Pi Lite lifecycle..."

if [[ "$STOP_EXISTING" == "1" ]]; then
    # Invoke the root-scoped stop script to clean up existing processes for this root
    bash "$PI_LITE_HOME/pi_lite_stop.sh" --root "$PROJECT_ROOT"
fi

# Write wrapper PID now that existing wrappers are stopped
mkdir -p "$PROJECT_ROOT/.pi_lite"
echo "$$" > "$PROJECT_ROOT/.pi_lite/wrapper.pid"

recover_stale_lock

SUBSTRATE_PID=""
if [[ -f "$LOCK_PATH" ]]; then
    if grep -q '"pid"' "$LOCK_PATH" 2>/dev/null; then
        LOCK_PID=$(grep -o '"pid"[[:space:]]*:[[:space:]]*[0-9]*' "$LOCK_PATH" | cut -d: -f2 | tr -d ' ' || true)
    else
        LOCK_PID=$(tr -cd '0-9' < "$LOCK_PATH" || true)
    fi
    if pid_alive "$LOCK_PID" && pid_cmd_contains "$LOCK_PID" "pi_server" && [[ -S "$SOCKET_PATH" ]]; then
        SUBSTRATE_PID="$LOCK_PID"
        echo "♻️  Reusing live Rust Substrate PID $SUBSTRATE_PID"
    fi
fi

if [[ -z "$SUBSTRATE_PID" ]]; then
    if [[ -S "$SOCKET_PATH" ]]; then
        if python3 -c "import socket; s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(0.5); s.connect('$SOCKET_PATH')" 2>/dev/null; then
            echo "⚠️  Warning: Socket path $SOCKET_PATH exists and appears live! Avoid corrupting active service."
        else
            # Socket exists but is dead/unreachable. Remove quietly (info-level equivalent/no warning noise).
            rm -f "$SOCKET_PATH"
        fi
    fi
    echo "🧠 [Phase 2] Starting Rust Substrate for root: $PROJECT_ROOT"
    "$SUBSTRATE_BIN" --root "$PROJECT_ROOT" --data-dir "$PROJECT_ROOT/.pi_lite" > "$LOG_DIR/substrate.log" 2>&1 &
    SUBSTRATE_PID=$!
    echo "$SUBSTRATE_PID" > "$LOCK_PATH"
    echo "   PID: $SUBSTRATE_PID — waiting for socket/RPC..."
else
    echo "🧠 [Phase 2] Rust Substrate already running for this root"
fi

for i in $(seq 1 15); do
    if [ -S "$SOCKET_PATH" ]; then
        echo "✅ Substrate socket present at $SOCKET_PATH (${i}s)"
        break
    fi
    if [ $i -eq 15 ]; then
        echo "❌ Substrate socket did not appear within 15s. Check $LOG_DIR/substrate.log"
        exit 1
    fi
    sleep 1
done

if ! wait_for_rpc status 15; then
    echo "❌ Substrate RPC did not become ready within 15s. Check $LOG_DIR/substrate.log"
    exit 1
fi

ln -sf "$SOCKET_PATH" "$CANONICAL_LINK"
echo "🔗 Isolated link: $CANONICAL_LINK -> $SOCKET_PATH"

echo "🌉 [Phase 3] Starting Python MCP Bridge (SSE)..."
VENV_PYTHON="$PI_LITE_HOME/mcp_server/.venv/bin/python3"
if [ ! -f "$VENV_PYTHON" ]; then
    echo "⚠️  Venv not found at $VENV_PYTHON, falling back to system python3"
    VENV_PYTHON="python3"
fi

# Kill any stale MCP bridge holding port 8000 before spawning a fresh one.
# Without this, a second start leaves two processes: new code can't bind,
# old code stays in service, and agents run against outdated behaviour.
EXISTING_MCP_PID=$(ss -tlnp 2>/dev/null | grep ':8000' | grep -oP 'pid=\K[0-9]+' | head -1 || true)
if [[ -n "$EXISTING_MCP_PID" ]]; then
    echo "🧹 Killing stale MCP bridge (PID $EXISTING_MCP_PID) on port 8000..."
    kill -9 "$EXISTING_MCP_PID" 2>/dev/null || true
    sleep 1
fi

MCP_TRANSPORT=sse PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" "$VENV_PYTHON" -m mcp_server.server > "$LOG_DIR/mcp_bridge.log" 2>&1 &
MCP_PID=$!
echo "$MCP_PID" > "$PROJECT_ROOT/.pi_lite/mcp.pid"
echo "✅ MCP Bridge started on port 8000 (PID: $MCP_PID)"

if [[ "$PRIME_TOPOLOGY" == "1" ]]; then
    echo "🗺️  Priming topology cache via scan_topology..."
    if python3 "$PI_LITE_HOME/scripts/rpc_probe.py" --socket "$SOCKET_PATH" --method scan_topology --params "{\"root\": \"$PROJECT_ROOT\"}" --timeout 60 > "$LOG_DIR/topology_prime.log" 2>&1; then
        echo "✅ Topology primed"
    else
        echo "⚠️  Topology priming failed. Dashboard readiness will show not_scanned/empty until scan_topology succeeds. See $LOG_DIR/topology_prime.log"
    fi
fi

echo "📊 Starting Telemetry Dashboard..."
PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" python3 "$PI_LITE_HOME/dashboard/server.py" > "$LOG_DIR/dashboard.log" 2>&1 &
DASHBOARD_PID=$!
echo "$DASHBOARD_PID" > "$PROJECT_ROOT/.pi_lite/dashboard.pid"
echo "✅ Dashboard active at http://localhost:8765"

echo ""
echo "🚀 Pi Lite is operational."
echo "   Pi Lite home: $PI_LITE_HOME"
echo "   Target root:  $PROJECT_ROOT"
echo "   Substrate:    PID $SUBSTRATE_PID (Unix Socket: $SOCKET_PATH)"
echo "   MCP Bridge:   http://localhost:8000/sse | PID $MCP_PID"
echo "   Dashboard:    http://localhost:8765 | PID $DASHBOARD_PID"
echo "   Lock file:    $LOCK_PATH"
echo ""
echo "Press Ctrl+C to terminate services started by this script."

trap "echo ''; echo '🛑 Shutting down bridge/dashboard...'; kill \$MCP_PID \${DASHBOARD_PID:-} 2>/dev/null; if [[ -n \"\$SUBSTRATE_PID\" ]]; then kill \$SUBSTRATE_PID 2>/dev/null || true; fi; rm -f \"\$PROJECT_ROOT/.pi_lite/mcp.pid\" \"\$PROJECT_ROOT/.pi_lite/dashboard.pid\" \"\$PROJECT_ROOT/.pi_lite/wrapper.pid\"; echo 'Done.'; exit" INT TERM
wait