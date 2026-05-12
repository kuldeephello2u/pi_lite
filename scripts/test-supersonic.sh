#!/bin/bash
pkill -f pi_server || true
rm -f /tmp/pi_lite_supersonic.sock ~/.pi_lite/active.sock
PI_LITE_FORENSICS=1 rust_core/target/release/pi_server --socket /tmp/pi_lite_supersonic.sock --lock /tmp/pi_lite_supersonic.lock > /tmp/substrate.log 2>&1 &
sleep 3
ln -sf /tmp/pi_lite_supersonic.sock ~/.pi_lite/active.sock
./scripts/pi-lite-cli get_status
