#!/bin/bash
# Unify with isolated path
HOME_PI_LITE="$HOME/.pi_lite"
mkdir -p "$HOME_PI_LITE"

rm -f "$HOME_PI_LITE/active.sock" "$HOME_PI_LITE/active_stream.sock" "$HOME_PI_LITE/active_rpc.sock" "$HOME_PI_LITE/active_rpc_stream.sock" /tmp/pi_lite_xray.sock /tmp/pi_lite_stream.sock
sleep 1
nohup ./target/release/pi_server \
  --socket "$HOME_PI_LITE/active_rpc.sock" \
  --stream "$HOME_PI_LITE/active_rpc_stream.sock" \
  --root "$(pwd)/.." \
  >/tmp/pi_out.log 2>&1 &
disown
echo "Started PID: $!"
sleep 8
echo "--- Process ---"
pgrep -fa pi_server | grep -v bash | head -2
echo "--- Socket ---"
ls -la "$HOME_PI_LITE/active_rpc.sock" 2>/dev/null || echo "No socket yet"
echo "--- Log ---"
tail -8 /tmp/pi_out.log
