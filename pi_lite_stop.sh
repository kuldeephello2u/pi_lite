#!/bin/bash
# --- Pi Lite: Root-Scoped Graceful Stopper (Lifecycle Hardened) ---
set -e

PI_LITE_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT=""

show_help() {
    echo "Usage: $0 --root <path> [--help]"
    echo ""
    echo "Options:"
    echo "  --root <path>       Absolute or relative path to the target project repository"
    echo "  --help              Display this help menu"
}

while [[ $# -gt 0 ]]; do
    case $1 in
        --root)
            ROOT="$2"
            shift 2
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

if [[ -z "$ROOT" ]]; then
    ROOT="$PWD"
fi

ROOT="$(readlink -f "$ROOT")"
PI_LITE_DIR="$ROOT/.pi_lite"

echo "🛑 Stopping Pi Lite services for root: $ROOT"

pid_alive() {
    local pid="$1"
    [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

stop_pid() {
    local pid_file="$1"
    local label="$2"
    local process_pattern="$3"

    if [[ ! -f "$pid_file" ]]; then
        return 0
    fi

    local pid
    pid=$(tr -cd '0-9' < "$pid_file" || true)

    if [[ -z "$pid" ]]; then
        rm -f "$pid_file"
        return 0
    fi

    if pid_alive "$pid"; then
        # Double check if command contains pattern to be safe
        if [[ -n "$process_pattern" ]]; then
            if ! ps -p "$pid" -o args= 2>/dev/null | grep -q "$process_pattern"; then
                echo "ℹ️  PID $pid in $pid_file does not match process pattern '$process_pattern'. Skipping."
                rm -f "$pid_file"
                return 0
            fi
        fi

        echo "   Stopping $label PID $pid..."
        kill "$pid" 2>/dev/null || true

        # Wait for termination (up to 5s)
        for _ in $(seq 1 25); do
            if ! pid_alive "$pid"; then
                break
            fi
            sleep 0.2
        done

        # Force kill if still alive
        if pid_alive "$pid"; then
            echo "   ⚠️  PID $pid is still alive, sending SIGKILL..."
            kill -9 "$pid" 2>/dev/null || true
        fi
    fi

    rm -f "$pid_file"
}

# Stop Dashboard (Python)
stop_pid "$PI_LITE_DIR/dashboard.pid" "Dashboard" "dashboard/server.py"

# Stop MCP Bridge (Python)
stop_pid "$PI_LITE_DIR/mcp.pid" "MCP Bridge" "mcp_server.server"

# Stop Wrapper (pi_lite_start.sh itself)
# We stop the wrapper AFTER mcp/dashboard but BEFORE the substrate to prevent it from respawning them
stop_pid "$PI_LITE_DIR/wrapper.pid" "Start Wrapper" "pi_lite_start.sh"

# Stop Substrate (Rust)
# Uses substrate.lock. Parse PID from JSON lock file
lock_path="$PI_LITE_DIR/substrate.lock"
if [[ -f "$lock_path" ]]; then
    lock_pid=""
    if grep -q '"pid"' "$lock_path" 2>/dev/null; then
        lock_pid=$(grep -o '"pid"[[:space:]]*:[[:space:]]*[0-9]*' "$lock_path" | cut -d: -f2 | tr -d ' ' || true)
    else
        lock_pid=$(tr -cd '0-9' < "$lock_path" || true)
    fi

    if [[ -n "$lock_pid" ]] && pid_alive "$lock_pid"; then
        if ps -p "$lock_pid" -o args= 2>/dev/null | grep -q "pi_server"; then
            echo "   Stopping Rust Substrate PID $lock_pid..."
            kill "$lock_pid" 2>/dev/null || true
            for _ in $(seq 1 25); do
                if ! pid_alive "$lock_pid"; then
                    break
                fi
                sleep 0.2
            done
            if pid_alive "$lock_pid"; then
                echo "   ⚠️  Substrate PID $lock_pid is still alive, sending SIGKILL..."
                kill -9 "$lock_pid" 2>/dev/null || true
            fi
        fi
    fi
    # DO NOT delete substrate.lock here either, just let it remain freed on disk.
fi

# Clean up socket symlink if it points to active_rpc.sock
CANONICAL_LINK="$HOME/.pi_lite/active_rpc.sock"
if [[ -L "$CANONICAL_LINK" ]]; then
    rm -f "$CANONICAL_LINK"
fi

echo "✅ Pi Lite services stopped cleanly for root: $ROOT"
