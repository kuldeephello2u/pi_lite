#!/bin/bash

# --- Pi Lite: Isolated Boot Sequence (V10 - Stable) ---
set -e

SUBSTRATE_BIN="./rust_core/target/release/pi_server"
DASHBOARD_APP="rust_core/dashboard/app.py"
MCP_SERVER="mcp_server/server.py"
LOG_DIR="./logs"
SOCKET_PATH="/tmp/pi_lite_xray.sock"
CANONICAL_LINK="$HOME/.pi_lite/active_rpc.sock"

mkdir -p "$LOG_DIR"
mkdir -p "$HOME/.pi_lite"

# ─── Phase 1: Clean Slate ──────────────────────────────────────────────────
echo "🧹 [Phase 1] Cleaning up existing Pi Lite processes..."
pkill -f "pi_server" 2>/dev/null || true
pkill -f "mcp_server/server.py" 2>/dev/null || true
fuser -k 8080/tcp 8081/tcp 8501/tcp 2>/dev/null || true
rm -f "$SOCKET_PATH"
sleep 1

# ─── Phase 2: Substrate Boot ──────────────────────────────────────────────
echo "🧠 [Phase 2] Starting Rust Substrate..."
$SUBSTRATE_BIN --project-root . --data-dir .pi_lite --telemetry-port 8081 > "$LOG_DIR/substrate.log" 2>&1 &
SUBSTRATE_PID=$!
echo "   PID: $SUBSTRATE_PID — waiting for socket..."

# Wait up to 15s for the substrate socket to actually become connectable
for i in $(seq 1 15); do
    if [ -S "$SOCKET_PATH" ] && nc -zU "$SOCKET_PATH" 2>/dev/null; then
        echo "✅ Substrate socket live at $SOCKET_PATH (${i}s)"
        break
    fi
    if [ $i -eq 15 ]; then
        echo "❌ Substrate failed to start within 15s. Check logs/substrate.log"
        exit 1
    fi
    sleep 1
done

# Register canonical symlink AFTER socket is confirmed live
ln -sf "$SOCKET_PATH" "$CANONICAL_LINK"
echo "🔗 Isolated link: $CANONICAL_LINK -> $SOCKET_PATH"

# ─── Phase 3: MCP Bridge & Dashboard ─────────────────────────────────────
echo "🌉 [Phase 3] Starting Python MCP Bridge..."
PYTHONPATH="$(pwd)" python3 -m mcp_server.server > "$LOG_DIR/mcp_bridge.log" 2>&1 &
MCP_PID=$!
echo "✅ MCP Bridge started (PID: $MCP_PID)"

if [[ "$1" == "--dashboard" ]]; then
    echo "📊 Launching Xray Command Center..."
    streamlit run $DASHBOARD_APP --server.port 8501 --server.headless true > "$LOG_DIR/dashboard.log" 2>&1 &
    DASHBOARD_PID=$!
    echo "✅ Dashboard active at http://localhost:8501"
fi

echo ""
echo "🚀 Pi Lite is fully operational."
echo "   Substrate:  http://localhost:8081 | PID $SUBSTRATE_PID"
echo "   MCP Bridge: PID $MCP_PID"
echo "   RPC Socket: $CANONICAL_LINK"
echo ""
echo "Press Ctrl+C to terminate all services."

trap "echo ''; echo '🛑 Shutting down...'; kill $SUBSTRATE_PID $MCP_PID ${DASHBOARD_PID:-} 2>/dev/null; echo 'Done.'; exit" INT TERM
wait
