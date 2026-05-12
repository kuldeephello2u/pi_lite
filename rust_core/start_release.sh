#!/bin/bash
pkill -9 -f pi_server 2>/dev/null
pkill -9 -f pi_lite 2>/dev/null
sleep 2
HOME_PI_LITE="$HOME/.pi_lite"
mkdir -p "$HOME_PI_LITE"
rm -f "$HOME_PI_LITE"/*.sock
rm -f "$HOME_PI_LITE"/*.lock

# Ensure we are in the rust_core directory
cd "$(dirname "$0")"

./target/release/pi_server \
  --socket "$HOME_PI_LITE/active_rpc.sock" \
  --stream "$HOME_PI_LITE/active_rpc_stream.sock" \
  --root "$(pwd)/.." \
  >> /tmp/pi_release.log 2>&1 &
disown
echo "Substrate started PID: $!"
