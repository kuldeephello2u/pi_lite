# Pi Lite Ensure Launcher User Guide (`scripts/pi_lite_ensure.sh`)

The `scripts/pi_lite_ensure.sh` script is a generic, project-neutral launcher designed to make background startup of Pi Lite deterministic, idempotent, and extremely reliable for IDEs, editor integrations, and agent workflows.

---

## 1. Core Invariants & Purpose

- **Idempotency**: If Pi Lite is already running and healthy for the target root, the script exits immediately (in less than 0.1 seconds) with a success code. It does not spawn duplicate processes or disrupt current activity.
- **Detached Lifetime**: If Pi Lite is offline or configured for a different root, the script boots the services using `nohup` in background daemon mode, shielding them from terminal hangup (`SIGHUP`) when the calling shell or IDE window closes.
- **Project Neutrality**: The script has no hardcoded dependencies on any specific repository (such as `option-chain-app`). Any directory containing an application can be passed via `--root`.
- **Validation**: It performs active, multi-point health checks:
  1. Inspects the target repository's lock file `"$ROOT"/.pi_lite/substrate.lock` and validates that the Rust substrate process is alive.
  2. Queries the standalone dashboard's `/api/topology-readiness` endpoint and verifies that `ready: true` is returned for this specific root.
  3. Queries the Unix-socket JSON-RPC `status` method using `scripts/rpc_probe.py` to ensure the core is answering requests.

---

## 2. Command Line Usage

Execute the script from the root of the Pi Lite repository:

```bash
bash scripts/pi_lite_ensure.sh --root <path_to_repository> [options]
```

### Options

| Flag | Argument | Description | Default |
|---|---|---|---|
| `--root` | `path` | **Required**. Absolute or relative path to the target repository to observe. | *None* |
| `--timeout` | `seconds` | Maximum time to poll for service readiness before returning an error. | `60` |
| `--no-prime` | *None* | Bypasses automated code topology cache priming during startup. | *Primes by default* |
| `--help` | *None* | Displays the help menu. | *None* |

---

## 3. Output Formats

### On Success
When all services are successfully verified and ready (or reused), the script exits with `0` and prints:

```text
🔍 Checking Pi Lite health for root: /home/kuldeep/Desktop/code/option-chain-app...
✅ Pi Lite is already running and healthy for this root!
=========================================
PI_LITE_READY=1
DASHBOARD=http://localhost:8765
ROOT=/home/kuldeep/Desktop/code/option-chain-app
=========================================
```

### On Failure / Timeout
If services fail to become healthy within the timeout window, the script prints the last 80 lines of the background server log (`logs/substrate_dashboard.log`) and exits with a non-zero code (`1`):

```text
❌ Error: Timeout waiting for Pi Lite to become ready!
------------------ Last 80 lines of substrate_dashboard.log ------------------
🧹 [Phase 1] Preparing Pi Lite lifecycle...
...
✅ Dashboard active at http://localhost:8765
----------------------------------------------------------------------------
```

---

## 4. Integration with IDE / Agent Workflows

To integrate the launcher as a pre-flight checklist before commencing agent reasoning or editing, execute the following shell command inside the agent wrapper:

```bash
# Pre-flight check
bash /path/to/pi_lite/scripts/pi_lite_ensure.sh --root "$PWD" --timeout 90
```

This guarantees that:
1. The Pi Lite MCP server is active on `http://127.0.0.1:8000`.
2. The interactive telemetry dashboard is available on `http://127.0.0.1:8765`.
3. The graph indices are fully primed and updated for the active directory context.
