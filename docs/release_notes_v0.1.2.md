# Pi Lite v0.1.2 Release Notes

## Theme

Observability wrapper hardening for agentic IDE operation.

This release preserves the deterministic advisory X-ray architecture while improving runtime visibility, recovery, and Antigravity task correlation ergonomics.

## Highlights

### Rust topology cache transparency

The Rust substrate now exports topology cache statistics directly in runtime status and `latest_status.json`.

Exposed fields:

```json
{
  "topology_cache": {
    "roots": 1,
    "hits": 0,
    "misses": 0,
    "invalidations": 0,
    "last_root": "/path/to/target-repo",
    "last_cached": true
  }
}
```

The dashboard no longer needs to infer topology cache state only from telemetry logs.

### Bridge-only recovery

Pi Lite now supports restarting the Python MCP bridge and dashboard without stopping the Rust substrate.

This preserves:

- Rust process uptime
- indexed graph state
- topology cache residency
- current target-root context

Added:

```text
scripts/reboot_bridge.sh
```

Dashboard endpoint:

```text
POST /api/reboot
```

MCP tool:

```text
reboot_bridge
```

### Dashboard recovery control

The telemetry dashboard now includes a `REBOOT BRIDGE` button wired to the bridge-only recovery endpoint.

The Cache Performance panel also displays Rust-owned topology cache state:

- topology hits
- topology misses
- topology hit rate
- topology invalidations
- roots
- last root
- last cached

### Antigravity outcome helpers

Agent-facing helper tools make task telemetry easier to record consistently:

- `task_started`
- `edit_completed`
- `tests_run`
- `commit_created`
- `task_abandoned`

These helpers keep the existing `record_outcome` pipeline while reducing prompt friction for agents.

### Robust startup path resolution

`pi_lite_start.sh` now resolves Pi Lite home from the script location instead of the caller's current directory.

This allows startup from arbitrary directories:

```bash
/home/kuldeep/Desktop/code/pi_lite/pi_lite_start.sh \
  --root /home/kuldeep/Desktop/code/option-chain-app
```

Startup logs now explicitly show:

```text
Pi Lite home: /home/kuldeep/Desktop/code/pi_lite
Target root:  /home/kuldeep/Desktop/code/option-chain-app
```

## Validation Summary

Validated against `option-chain-app`:

- cold topology scan around hundreds of milliseconds
- warm cached topology scan around tens of milliseconds
- topology cache stats visible in `latest_status.json`
- bridge-only reboot preserved Rust substrate PID and uptime
- dashboard reboot endpoint and button operated correctly
- Antigravity outcome helper tools were present
- no Python topology fallback was reintroduced

## Compatibility

Canonical MCP analysis tools remain stable:

- `inspect_file`
- `analyze_impact`
- `trace_dependencies`
- `status`
- `check_architecture`
- `scan_topology`
- `trace_service_flow`

Additional operational/helper tools:

- `record_outcome`
- `task_started`
- `edit_completed`
- `tests_run`
- `commit_created`
- `task_abandoned`
- `reboot_bridge`

## Known Notes

- A full topology scan is still expected after startup or candidate source/config file changes.
- Warm cached topology calls should be significantly faster.
- `reboot_bridge` restarts only Python wrapper processes; it does not restart the Rust substrate.
- Pi Lite remains advisory-only and does not perform policy enforcement or autonomous editing.

## Recommended Validation Commands

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m py_compile mcp_server/server.py dashboard/summary.py dashboard/server.py scripts/benchmark_topology_rpc.py
```

Runtime check:

```bash
bash pi_lite_start.sh --root /path/to/target-repo
python scripts/benchmark_topology_rpc.py \
  --root /path/to/target-repo \
  --service backend \
  --runs 5
bash scripts/reboot_bridge.sh --root /path/to/target-repo
```
