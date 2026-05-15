#!/bin/bash

# --- Pi Lite: Isolated Boot Sequence (V10 - Stable) ---
set -e

PI_LITE_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$PWD"

while [[ $# -gt 0 ]]; do
    case $1 in
        --root)
            PROJECT_ROOT="$2"
            shift 2
            ;;
        *)
            shift
            ;;
    esac
done

# Convert to absolute path
PROJECT_ROOT=$(readlink -f "$PROJECT_ROOT")

SUBSTRATE_BIN="$PI_LITE_HOME/rust_core/target/debug/pi_server"
if [ "$PI_LITE_HOME/rust_core/target/release/pi_server" -nt "$SUBSTRATE_BIN" ]; then
    SUBSTRATE_BIN="$PI_LITE_HOME/rust_core/target/release/pi_server"
fi

MCP_SERVER="$PI_LITE_HOME/mcp_server/server.py"
LOG_DIR="$PI_LITE_HOME/logs"
SOCKET_PATH="/tmp/pi_lite_xray.sock"
CANONICAL_LINK="$HOME/.pi_lite/active_rpc.sock"

mkdir -p "$LOG_DIR"
mkdir -p "$HOME/.pi_lite"

# ─── Phase 1: Clean Slate ──────────────────────────────────────────────────
echo "🧹 [Phase 1] Cleaning up existing Pi Lite processes..."
pkill -f "pi_server" 2>/dev/null || true
pkill -f "mcp_server/server.py" 2>/dev/null || true
pkill -f "mcp_server.server" 2>/dev/null || true
pkill -f "dashboard/server.py" 2>/dev/null || true
fuser -k 8000/tcp 8080/tcp 8081/tcp 8501/tcp 8765/tcp 2>/dev/null || true
rm -f "$SOCKET_PATH"
sleep 1

# ─── Phase 2: Substrate Boot ──────────────────────────────────────────────
echo "🧠 [Phase 2] Starting Rust Substrate for root: $PROJECT_ROOT"
$SUBSTRATE_BIN --root "$PROJECT_ROOT" --data-dir "$PROJECT_ROOT/.pi_lite" > "$LOG_DIR/substrate.log" 2>&1 &
SUBSTRATE_PID=$!
echo "   PID: $SUBSTRATE_PID — waiting for socket..."

# Wait up to 15s for the substrate socket to actually become connectable
for i in $(seq 1 15); do
    if [ -S "$SOCKET_PATH" ] && nc -zU "$SOCKET_PATH" 2>/dev/null; then
        echo "✅ Substrate socket live at $SOCKET_PATH (${i}s)"
        break
    fi
    if [ $i -eq 15 ]; then
        echo "❌ Substrate failed to start within 15s. Check $LOG_DIR/substrate.log"
        exit 1
    fi
    sleep 1
done

# Register canonical symlink AFTER socket is confirmed live
ln -sf "$SOCKET_PATH" "$CANONICAL_LINK"
echo "🔗 Isolated link: $CANONICAL_LINK -> $SOCKET_PATH"

# ─── Phase 3: MCP Bridge & Dashboard ─────────────────────────────────────
echo "🌉 [Phase 3] Starting Python MCP Bridge (SSE)..."
VENV_PYTHON="$PI_LITE_HOME/mcp_server/.venv/bin/python3"
if [ ! -f "$VENV_PYTHON" ]; then
    echo "⚠️  Venv not found at $VENV_PYTHON, falling back to system python3"
    VENV_PYTHON="python3"
fi

MCP_TRANSPORT=sse PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" "$VENV_PYTHON" -m mcp_server.server > "$LOG_DIR/mcp_bridge.log" 2>&1 &
MCP_PID=$!
echo "✅ MCP Bridge started on port 8000 (PID: $MCP_PID)"

# Starting the dashboard
echo "📊 Starting Telemetry Dashboard..."
PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" python3 "$PI_LITE_HOME/dashboard/server.py" > "$LOG_DIR/dashboard.log" 2>&1 &
DASHBOARD_PID=$!
echo "✅ Dashboard active at http://localhost:8765"

echo ""
echo "🚀 Pi Lite is fully operational."
echo "   Pi Lite home: $PI_LITE_HOME"
echo "   Target root:  $PROJECT_ROOT"
echo "   Substrate:    PID $SUBSTRATE_PID (Unix Socket: $SOCKET_PATH)"
echo "   MCP Bridge:   http://localhost:8000/sse | PID $MCP_PID"
echo "   Dashboard:    http://localhost:8765 | PID $DASHBOARD_PID"
echo ""
echo "Press Ctrl+C to terminate all services."

trap "echo ''; echo '🛑 Shutting down...'; kill $SUBSTRATE_PID $MCP_PID ${DASHBOARD_PID:-} 2>/dev/null; echo 'Done.'; exit" INT TERM
wait
