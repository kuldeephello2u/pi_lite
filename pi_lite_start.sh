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

CBM_BIN="$PI_LITE_HOME/.pi_lite/bin/codebase-memory-mcp"
if [ ! -f "$CBM_BIN" ]; then
    echo "⬇️  Downloading codebase-memory-mcp binary..."
    mkdir -p "$PI_LITE_HOME/.pi_lite/bin"
    OS=$(uname -s | tr '[:upper:]' '[:lower:]')
    ARCH=$(uname -m)
    if [ "$ARCH" = "x86_64" ]; then ARCH="amd64"; fi
    if [ "$ARCH" = "aarch64" ]; then ARCH="arm64"; fi
    TAR_FILE="codebase-memory-mcp-${OS}-${ARCH}.tar.gz"
    # In case of real downloading, use latest release
    curl -fsSL -o "/tmp/$TAR_FILE" "https://github.com/DeusData/codebase-memory-mcp/releases/latest/download/$TAR_FILE"
    tar xzf "/tmp/$TAR_FILE" -C "/tmp" 2>/dev/null || true
    if [ -f "/tmp/codebase-memory-mcp" ]; then
        mv "/tmp/codebase-memory-mcp" "$CBM_BIN"
        chmod +x "$CBM_BIN"
    else
        echo "⚠️ Failed to extract codebase-memory-mcp."
    fi
    rm -f "/tmp/$TAR_FILE"
fi

LOG_DIR="$PI_LITE_HOME/logs"
SOCKET_PATH="/tmp/pi_lite_xray.sock"
CANONICAL_LINK="/tmp/.pi_lite/active_rpc.sock"
LOCK_PATH="$PROJECT_ROOT/.pi_lite/substrate.lock"

mkdir -p "$LOG_DIR"
mkdir -p "$HOME/.pi_lite"
mkdir -p "/tmp/.pi_lite"
mkdir -p "$PROJECT_ROOT/.pi_lite"

# Persist active root pointer for decoupled MCP stdio bridge & tools
echo "$PROJECT_ROOT" > "$HOME/.pi_lite/active_root"
echo "$PROJECT_ROOT" > "/tmp/.pi_lite/active_root"

# Ensure .pi_lite/ is ignored by git if target is a git repository
if [ -d "$PROJECT_ROOT/.git" ] && [ -f "$PROJECT_ROOT/.gitignore" ]; then
    if ! grep -q "^\.pi_lite" "$PROJECT_ROOT/.gitignore" 2>/dev/null; then
        echo -e "\n.pi_lite/" >> "$PROJECT_ROOT/.gitignore"
    fi
fi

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


echo "🧠 [Phase 2] Indexing Target Repository via CBM..."
"$CBM_BIN" cli index_repository "{\"repo_path\": \"$PROJECT_ROOT\"}"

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
echo "$MCP_PID" > "$LOCK_PATH"
echo "✅ MCP Bridge started on port 8000 (PID: $MCP_PID)"

if [[ "$PRIME_TOPOLOGY" == "1" ]]; then
    echo "🗺️  Priming topology cache via CBM..."
    if python3 "$PI_LITE_HOME/scripts/prime_cbm_topology.py" --root "$PROJECT_ROOT" > "$LOG_DIR/topology_prime.log" 2>&1; then
        echo "✅ Topology primed"
    else
        echo "⚠️  Topology priming failed. Dashboard readiness will show not_scanned/empty until scan_topology succeeds. See $LOG_DIR/topology_prime.log"
    fi
fi

DASHBOARD_PORT="${PI_LITE_DASHBOARD_PORT:-8766}"
echo "📊 Starting Telemetry Dashboard on port $DASHBOARD_PORT..."
PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" python3 "$PI_LITE_HOME/dashboard/server.py" --port "$DASHBOARD_PORT" > "$LOG_DIR/dashboard.log" 2>&1 &
DASHBOARD_PID=$!
echo "$DASHBOARD_PID" > "$PROJECT_ROOT/.pi_lite/dashboard.pid"
echo "✅ Dashboard active at http://localhost:$DASHBOARD_PORT"

echo ""
echo "🚀 Pi Lite is operational."
echo "   Pi Lite home: $PI_LITE_HOME"
echo "   Target root:  $PROJECT_ROOT"
echo "   Substrate:    PID $SUBSTRATE_PID (Unix Socket: $SOCKET_PATH)"
echo "   MCP Bridge:   http://localhost:8000/sse | PID $MCP_PID"
echo "   Dashboard:    http://localhost:$DASHBOARD_PORT | PID $DASHBOARD_PID"
echo "   Lock file:    $LOCK_PATH"
echo ""
echo "Press Ctrl+C to terminate services started by this script."

trap "echo ''; echo '🛑 Shutting down bridge/dashboard...'; kill \$MCP_PID \${DASHBOARD_PID:-} 2>/dev/null; if [[ -n \"\$SUBSTRATE_PID\" ]]; then kill \$SUBSTRATE_PID 2>/dev/null || true; fi; rm -f \"\$PROJECT_ROOT/.pi_lite/mcp.pid\" \"\$PROJECT_ROOT/.pi_lite/dashboard.pid\" \"\$PROJECT_ROOT/.pi_lite/wrapper.pid\"; echo 'Done.'; exit" INT TERM
wait