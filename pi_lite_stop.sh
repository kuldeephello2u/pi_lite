#!/bin/bash
# --- Pi Lite: Root-Scoped Soft Stopper (Lifecycle Hardened) ---
set -e

PI_LITE_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT=""
TIMEOUT=15
FORCE=0

show_help() {
    echo "Usage: $0 --root <path> [--timeout <seconds>] [--force] [--help]"
    echo ""
    echo "Options:"
    echo "  --root <path>       Absolute or relative path to the target project repository"
    echo "  --timeout <secs>    Grace period before warning/killing in seconds (default: 15)"
    echo "  --force             Send SIGKILL if process fails to stop within timeout"
    echo "  --help              Display this help menu"
}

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
        --force)
            FORCE=1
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

if [[ -z "$ROOT" ]]; then
    ROOT="$PWD"
fi

ROOT="$(readlink -f "$ROOT")"
PI_LITE_DIR="$ROOT/.pi_lite"

echo "🛑 Stopping Pi Lite services for root: $ROOT (Timeout: ${TIMEOUT}s, Force: ${FORCE})"

pid_alive() {
    local pid="$1"
    [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

FAILED=0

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
            local cmd_args
            cmd_args=$(ps -p "$pid" -o args= 2>/dev/null || true)
            if ! echo "$cmd_args" | grep -q "$process_pattern"; then
                echo "   ℹ️  PID $pid in $pid_file does not match process pattern '$process_pattern'. Skipping."
                rm -f "$pid_file"
                return 0
            fi
        fi

        echo "   Stopping $label PID $pid (SIGTERM)..."
        kill -15 "$pid" 2>/dev/null || true

        # Wait for termination
        local steps=$((TIMEOUT * 5))
        local terminated=0
        for _ in $(seq 1 "$steps"); do
            if ! pid_alive "$pid"; then
                terminated=1
                break
            fi
            sleep 0.2
        done

        # Handle hung process
        if [[ "$terminated" -eq 0 ]]; then
            if [[ "$FORCE" -eq 1 ]]; then
                echo "   ⚠️  PID $pid is still alive, sending SIGKILL (--force enabled)..."
                kill -9 "$pid" 2>/dev/null || true
                rm -f "$pid_file"
            else
                echo "   ❌ Warning: PID $pid ($label) did not stop within ${TIMEOUT}s limit!"
                return 1
            fi
        else
            echo "   ✅ Stopped $label PID $pid gracefully"
            rm -f "$pid_file"
        fi
    else
        rm -f "$pid_file"
    fi

    return 0
}

# 1. Stop Dashboard (Python)
stop_pid "$PI_LITE_DIR/dashboard.pid" "Dashboard" "dashboard/server.py" || FAILED=1

# 2. Stop MCP Bridge (Python)
stop_pid "$PI_LITE_DIR/mcp.pid" "MCP Bridge" "mcp_server.server" || FAILED=1

# 3. Stop Wrapper (pi_lite_start.sh itself)
# Stop the wrapper AFTER mcp/dashboard but BEFORE the substrate to prevent respawns
stop_pid "$PI_LITE_DIR/wrapper.pid" "Start Wrapper" "pi_lite_start.sh" || FAILED=1

# 4. Stop Substrate (Rust)
# Uses substrate.lock. Verify process identity and root bounds
lock_path="$PI_LITE_DIR/substrate.lock"
lock_pid=""
if [[ -f "$lock_path" ]]; then
    if grep -q '"pid"' "$lock_path" 2>/dev/null; then
        lock_pid=$(grep -o '"pid"[[:space:]]*:[[:space:]]*[0-9]*' "$lock_path" | cut -d: -f2 | tr -d ' ' || true)
    else
        lock_pid=$(tr -cd '0-9' < "$lock_path" || true)
    fi

    if [[ -n "$lock_pid" ]] && pid_alive "$lock_pid"; then
        cmd_args=$(ps -p "$lock_pid" -o args= 2>/dev/null || true)

        matched=0
        if echo "$cmd_args" | grep -q "pi_server"; then
            if echo "$cmd_args" | grep -q -F "$ROOT" || echo "$cmd_args" | grep -q -F "$PI_LITE_DIR"; then
                matched=1
            fi
        fi

        if [[ "$matched" -eq 1 ]]; then
            echo "   Stopping Rust Substrate PID $lock_pid (SIGTERM)..."
            kill -15 "$lock_pid" 2>/dev/null || true

            # Wait for termination
            steps=$((TIMEOUT * 5))
            terminated=0
            for _ in $(seq 1 "$steps"); do
                if ! pid_alive "$lock_pid"; then
                    terminated=1
                    break
                fi
                sleep 0.2
            done

            if [[ "$terminated" -eq 0 ]]; then
                if [[ "$FORCE" -eq 1 ]]; then
                    echo "   ⚠️  Substrate PID $lock_pid is still alive, sending SIGKILL (--force enabled)..."
                    kill -9 "$lock_pid" 2>/dev/null || true
                else
                    echo "   ❌ Warning: Rust Substrate PID $lock_pid did not stop within ${TIMEOUT}s limit!"
                    FAILED=1
                fi
            else
                echo "   ✅ Stopped Rust Substrate PID $lock_pid gracefully"
            fi
        else
            echo "   ℹ️  Substrate lock PID $lock_pid does not match this root or process pattern. Skipping."
        fi
    fi
fi

# 5. Clean up canonical symlink only if we own it
CANONICAL_LINK="$HOME/.pi_lite/active_rpc.sock"
if [[ -L "$CANONICAL_LINK" ]]; then
    target_path=$(readlink -f "$CANONICAL_LINK" || true)

    safe_to_remove=0
    if [[ -z "$target_path" || ! -e "$target_path" ]]; then
        safe_to_remove=1
    else
        # Find all other live substrates
        if [[ -n "$lock_pid" ]]; then
            other_servers=$(pgrep -f "pi_server" | grep -v "$lock_pid" || true)
        else
            other_servers=$(pgrep -f "pi_server" || true)
        fi

        if [[ -z "$other_servers" ]]; then
            safe_to_remove=1
        fi
    fi

    if [[ "$safe_to_remove" -eq 1 ]]; then
        echo "   Removing canonical RPC socket symlink (proven ownership or stale target): $CANONICAL_LINK"
        rm -f "$CANONICAL_LINK"
    else
        echo "   ⚠️  Warning: Cannot prove sole ownership of canonical symlink $CANONICAL_LINK (other active substrates exist). Leaving link intact."
    fi
fi

# 6. Clean up socket file if dead/unreachable
SOCKET_PATH="/tmp/pi_lite_xray.sock"
if [[ -S "$SOCKET_PATH" ]]; then
    if ! python3 -c "import socket; s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(0.5); s.connect('$SOCKET_PATH')" 2>/dev/null; then
        rm -f "$SOCKET_PATH"
    fi
fi

if [[ "$FAILED" -ne 0 ]]; then
    echo "❌ One or more services failed to stop gracefully."
    exit 1
else
    echo "✅ Pi Lite services stopped cleanly for root: $ROOT"
    exit 0
fi
