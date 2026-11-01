#!/usr/bin/env bash
set -euo pipefail

PI_LITE_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_ROOT="${PI_LITE_ROOT:-$(pwd)}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root)
      PROJECT_ROOT="$2"
      shift 2
      ;;
    *)
      shift
      ;;
  esac
done

PROJECT_ROOT="$(readlink -f "$PROJECT_ROOT")"
LOG_DIR="$PI_LITE_HOME/logs"
mkdir -p "$LOG_DIR"

VENV_PYTHON="$PI_LITE_HOME/mcp_server/.venv/bin/python3"
if [[ ! -f "$VENV_PYTHON" ]]; then
  VENV_PYTHON="python3"
fi

echo "Rebooting Pi Lite Python bridge/dashboard only."
echo "Pi Lite home: $PI_LITE_HOME"
echo "Target root:  $PROJECT_ROOT"

DASHBOARD_PORT="${PI_LITE_DASHBOARD_PORT:-8766}"

pkill -f "mcp_server.server" 2>/dev/null || true
pkill -f "mcp_server/server.py" 2>/dev/null || true
pkill -f "dashboard/server.py" 2>/dev/null || true
fuser -k 8000/tcp "${DASHBOARD_PORT}/tcp" 2>/dev/null || true
sleep 1

if command -v setsid >/dev/null 2>&1; then
  setsid env MCP_TRANSPORT=sse PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" "$VENV_PYTHON" -m mcp_server.server > "$LOG_DIR/mcp_bridge.log" 2>&1 &
  MCP_PID=$!
  disown $MCP_PID || true

  setsid env PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" python3 "$PI_LITE_HOME/dashboard/server.py" --port "$DASHBOARD_PORT" > "$LOG_DIR/dashboard.log" 2>&1 &
  DASHBOARD_PID=$!
  disown $DASHBOARD_PID || true
else
  nohup env MCP_TRANSPORT=sse PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" "$VENV_PYTHON" -m mcp_server.server > "$LOG_DIR/mcp_bridge.log" 2>&1 &
  MCP_PID=$!
  disown $MCP_PID || true

  nohup env PI_LITE_ROOT="$PROJECT_ROOT" PYTHONPATH="$PI_LITE_HOME" python3 "$PI_LITE_HOME/dashboard/server.py" --port "$DASHBOARD_PORT" > "$LOG_DIR/dashboard.log" 2>&1 &
  DASHBOARD_PID=$!
  disown $DASHBOARD_PID || true
fi

echo "MCP Bridge restarted on port 8000 (PID: $MCP_PID)"
echo "Dashboard restarted at http://127.0.0.1:${DASHBOARD_PORT} (PID: $DASHBOARD_PID)"
echo "Rust substrate was not stopped."


