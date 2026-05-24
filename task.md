# Pi-Lite Rust Substrate I/O Amplification Fix Tasks

- `[x]` Audit existing files to understand current implementation of exports and ServerState.
- `[x]` Update `/home/kuldeep/Desktop/code/pi_lite/rust_core/src/types.rs` with the new fields and metrics.
- `[x]` Update `/home/kuldeep/Desktop/code/pi_lite/rust_core/src/main/mod.rs` (initialization, startup export, file watcher hook, shutdown hook).
- `[x]` Update `/home/kuldeep/Desktop/code/pi_lite/rust_core/src/main/rpc.rs` (export_status split, atomic write, update handle_request logic).
- `[x]` Update `/home/kuldeep/Desktop/code/pi_lite/dashboard/summary.py` to check `topology_full.json` first.
- `[x]` Implement `/home/kuldeep/Desktop/code/pi_lite/tests/test_io_throttling.py` to verify the throttling behavior.
- `[x]` Run the Pi-Lite Preflight script.
- `[x]` Run cargo tests and pytests to verify correctness.
- `[x]` Perform manual verification.
- `[x]` Check git status, commit, and push.
