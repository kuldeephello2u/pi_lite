#!/bin/bash
# --- Pi Lite: scripts/pi_lite_stop.sh Delegation Wrapper ---
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/../pi_lite_stop.sh" "$@"
