# Generic Pi Lite Observability Substrate Service Plan

This document defines the architectural blueprint and dynamic workspace model to transform **Pi Lite** into a generic, polyglot, and highly reusable Model Context Protocol (MCP) observability substrate.

> [!IMPORTANT]
> **DOCUMENTATION AND AUDIT ONLY**: This is a pure planning deliverable. No Systemd services will be installed, no `systemctl` commands will be run, and no runtime changes will be introduced to any repository during this phase.

---

## 1. Problem Statement

The current execution mechanics of Pi Lite suffer from severe lifecycle fragility and architectural coupling that prevent multi-repository reuse:

### A. Lifecycle Fragility of Foreground Execution
Currently, starting Pi Lite requires executing `pi_lite_start.sh` inside an active terminal session. This approach creates several points of failure:
* **Terminal Closure (SIGHUP cascading)**: The running processes (the Rust substrate `pi_server`, the Python MCP Bridge, and the dashboard `server.py`) are spawned as children of the terminal's shell process. Closing the terminal sends a `SIGHUP` (Signal Hang Up) to the shell, which automatically propagates a `SIGTERM`/`SIGKILL` to all background child processes, terminating the entire substrate.
* **Transient Sockets and Ports**: Because lock files and Unix domain sockets (`/tmp/pi_lite_xray.sock`) are transient, any system reboot or temporal directory sweep leaves the dashboard and MCP connection in a permanently orphaned, broken state until a manual shell reboot is initiated.

### B. Project-Specific Coupling (The Hardcoding Anti-Pattern)
Designing the Systemd service or start script to target a single codebase via parameters like:
```bash
--root /home/kuldeep/Desktop/code/option-chain-app
```
is a major architectural violation:
* **Breaks Reusability**: Tying the telemetry substrate to a single repository makes it impossible to observe other applications on the same machine without rewriting system scripts.
* **Circular Dependency**: The observed repository (`option-chain-app`) acts as the owner and driver of the diagnostic tool, introducing tight coupling between runtime business logic and detached observability components.
* **Port Lockups**: If a developer works across multiple repositories, creating project-specific units (e.g., `pi-lite-option-chain.service`) locks standard communication ports (`8000` for MCP, `8765` for the dashboard). This prevents concurrent workspace diagnostics due to address-in-use port collisions.

---

## 2. Correct Design Goal

To make Pi Lite a first-class, polyglot MCP observability tool, it must be engineered around the following core invariants:

* **Generic User Service**: Pi Lite runs as a generic, user-level background daemon, completely detached from the lifetime of any IDE window or terminal shell.
* **Workspace Neutrality at Boot**: When the daemon starts, it does not target or index any directory. It initializes in a **neutral/idle state**, waiting to be dynamically attached to a workspace.
* **Dynamic Workspace Selection**: Project roots are bound to the running substrate dynamically at runtime, allowing the same daemon to observe `option-chain-app`, a Rust server, or a Node.js project sequentially.
* **Advisory & Passive Signal-Only**: Pi Lite exists solely to provide deterministic X-ray insights (dependency structures, route mappings, impact graphs). It **must never** exercise gating, policy enforcement, automatic code refactoring, or active governance behavior.

---

## 3. Proposed Generic Systemd Architecture

The conceptual design for the user-level background daemon is defined as follows:

```ini
[Unit]
Description=Pi Lite MCP Observability Substrate
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/kuldeep/Desktop/code/pi_lite
# Starts the substrate in neutral service-mode, ready for dynamic workspace attach
ExecStart=/bin/bash /home/kuldeep/Desktop/code/pi_lite/pi_lite_start.sh --service-mode
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
```

> [!NOTE]
> **Neutral Mode Support**: Currently, `pi_lite_start.sh` requires a `--root` argument. In the proposed Phase B migration, a new `--service-mode` flag will be implemented to bypass this requirement, allowing the services to boot in an un-indexed, neutral state.

---

## 4. Workspace Binding Model

To attach a dynamic workspace root to the running substrate at runtime, we evaluate four possible binding models:

```
                          ┌───────────────────────────┐
                          │  Pi Lite Daemon (Neutral) │
                          └─────────────┬─────────────┘
                                        │
         ┌──────────────────────┬───────┴───────┬──────────────────────┐
         ▼                      ▼               ▼                      ▼
  [ MCP Initialize ]     [ CLI Attach ]  [ Config File ]       [ Env Default ]
```

### A. MCP Initialize Payload
The client IDE automatically passes the workspace path inside the JSON-RPC `initialize` handshake:
```json
{
  "method": "initialize",
  "params": {
    "rootUri": "file:///home/kuldeep/Desktop/code/option-chain-app",
    "workspaceFolders": [
      {
        "uri": "file:///home/kuldeep/Desktop/code/option-chain-app",
        "name": "option-chain-app"
      }
    ]
  }
}
```
* **Pros**: 
  * Fully automated by the IDE/editor client.
  * Zero developer friction.
  * Ensures the active agent context matches the substrate index immediately.
* **Cons**: Relies on the client correctly transmitting the `initialize` payload.
* **Agent-Friendliness**: **Excellent**. The agent automatically receives the context of the workspace it is actively operating in.
* **Risk of Split-Brain**: **Low**. The workspace path is tied directly to the lifecycle of the active MCP session.
* **Recommendation**: **Primary Dynamic Binding Mechanism**.

### B. CLI Attach Command
A developer explicitly attaches a workspace from their active terminal:
```bash
pi-lite attach /home/kuldeep/Desktop/code/option-chain-app
```
* **Pros**: 
  * High deterministic control.
  * Independent of the IDE or agent initialization state.
* **Cons**: Requires manual developer execution when switching contexts.
* **Agent-Friendliness**: **Medium**. The agent must rely on the developer having run the command, or must spawn its own shell attachment commands.
* **Risk of Split-Brain**: **Medium**. If multiple terminal tabs are open to different repositories, they will fight over the single shared substrate.
* **Recommendation**: **Secondary Control Mechanism** (highly useful for manual dashboard overrides).

### C. Workspace Configuration File (`~/.config/pi-lite/workspaces.toml`)
A persistent configuration file maintains a registry of known workspaces:
```toml
[workspaces]
active = "option-chain-app"

[paths]
option-chain-app = "/home/kuldeep/Desktop/code/option-chain-app"
trading-engine = "/home/kuldeep/Desktop/code/trading-engine"
```
* **Pros**:
  * Declarative, persistent state.
  * Survives system restarts.
* **Cons**: Requires dynamic file watchers; potential path drift if folders are moved.
* **Agent-Friendliness**: **Medium**. The agent can read/write the configuration, but it is less dynamic than inline payloads.
* **Risk of Split-Brain**: **Low**. The config acts as the absolute source of truth.
* **Recommendation**: **Optional Persistence Layer** to save developer preferences.

### D. Environment Variable Default (`PI_LITE_DEFAULT_ROOT`)
Specifying a fallback directory via shell environment configuration:
```bash
export PI_LITE_DEFAULT_ROOT=/home/kuldeep/Desktop/code/option-chain-app
```
* **Pros**: Simple to define in user profile `.bashrc`/`.zshrc`.
* **Cons**: Static; difficult to change dynamically across active terminals.
* **Agent-Friendliness**: **Low**. Environment variables are often lost inside decoupled runner sessions.
* **Risk of Split-Brain**: **High** if different shells have different exports.
* **Recommendation**: **Bypassed** in favor of the more reliable MCP/CLI models.

---

## 5. Recommended Integrated Design

We recommend a **Hybrid Dynamic Binding** system:

```
1. systemd starts pi-lite.service ────────► Spawns in Neutral Mode (Idle)
2. IDE opens option-chain-app ───────────► Sending "initialize" JSON-RPC
3. Python MCP Bridge receives rootUri ────► Sends "ATTACH /path" to Rust Substrate
4. Rust Substrate indexes path ──────────► Primed & Broadcasting Signals
```

1. **Neutral Startup**: The Systemd daemon boots neutral. The Rust core, Python MCP Bridge, and web dashboard are all online, but no folder is indexed.
2. **Auto-Attach via MCP**: The moment an agent session initializes, the bridge extracts the workspace path and sends an internal `ATTACH <path>` signal to the substrate.
3. **Manual CLI Override**: Developers can execute `pi-lite attach <path>` at any time to explicitly force re-priming.
4. **Persisted History**: An optional `workspaces.toml` saves the list of previously observed paths so the dashboard can present a quick-switch interface.

---

## 6. Dashboard Requirements

When running in dynamic mode, the Telemetry Dashboard at `http://localhost:8765/` must present workspace awareness:

* **Header Indicators**:
  * **Active Workspace Path**: Displays the absolute local path currently indexed (e.g. `/home/kuldeep/Desktop/code/option-chain-app`).
  * **Current State**: Displays one of:
    * `NEUTRAL` (Idle, awaiting attachment).
    * `ATTACHED` (Successfully indexing codebases).
    * `DEGRADED` (Workspace unreachable or permission errors).
* **Metadata telemetry**:
  * **Workspace Generation ID**: A unique hash generated per index cycle to ensure the client is viewing the latest layout.
  * **Last Topology Prime Time**: Timestamp showing when the static code topology graph was last refreshed.
* **Aesthetic Warnings**: If in `NEUTRAL` mode, display a prominent, beautifully styled alert advising: *"No active workspace attached. Open a codebase using an integrated agent or run 'pi-lite attach <path>' to prime telemetry."*
* **Control Actions**: A clean visual button or input field enabling developers to paste a different local directory path and re-prime the substrate on the fly.

---

## 7. Logging Requirements

Logging must be genericized and decoupled from specific application codebases:

* **Generic Naming**: Eliminate all application-specific variables from general logs. Standard logging output goes strictly to:
  * `/home/kuldeep/Desktop/code/pi_lite/logs/substrate.log`
  * `/home/kuldeep/Desktop/code/pi_lite/logs/dashboard.log`
* **Systemd Journal Integration**: When running inside the unit, stdout and stderr are routed to the system systemd journal, enabling clean diagnostic tracing:
  ```bash
  journalctl --user -u pi-lite.service -f
  ```
* **Workspace Tracing**: Workspace-specific indexing logs must print the short name or a hash of the target directory (e.g., `[WATCHER] Re-indexing workspace: [option-chain-app]`) to keep multi-repo tracking readable.
* **Quiet Restarts**: Ensure that dynamic workspace switching does not trigger massive service restarts. The substrate process should remain alive while internally reloading its state.

---

## 8. Safety & Process Isolation Requirements

To prevent Pi Lite from behaving aggressively or interfering with developer environments:

* **No Brute-Force Killing**: Eliminate all global process-killing commands like `pkill -f mcp_server.server` or global socket reclamation `fuser -k 8000/tcp`. These commands kill active agent sessions in unrelated repositories.
* **Service Process Group Control**: Systemd automatically wraps all processes spawned under `ExecStart` inside a single Linux control group (**Cgroup**). Stopping or reloading the service cleans up only the subprocesses belonging strictly to the active systemd unit, ensuring complete isolation from other tools.
* **Passive Signal Protocol**: Under no circumstances will Pi Lite execute automatic refactoring, insert file gates, delete codebase files, or apply code changes. It remains strictly an advisory telemetry signal.

---

## 9. Migration Plan from legacy `pi_lite_start.sh`

The migration to the generic service model will proceed in isolated phases:

```
[Phase A: Doc Plan] ──► [Phase B0: Ensure Launcher] ──► [Phase B1: Service-Mode] ──► [Phase C: Attach protocol] ──► [Phase D: Dashboard UI] ──► [Phase E: Systemd]
```

* **Phase A — Documentation Only (Completed)**:
  * Draft the architectural blueprint and dynamic model.
  * Introduce zero runtime changes; keep standard execution paths untouched.
* **Phase B0 — Ensure Launcher (Completed & Verified)**:
  * Create `scripts/pi_lite_ensure.sh`, a generic project-neutral launcher that validates a `--root` argument.
  * Perform active health checks via `/api/topology-readiness` and `rpc_probe.py` status.
  * Ensure subsequent health checks do not duplicate processes and reuse healthy running instances.
  * Provide detached background daemon starting via `nohup`.
* **Phase B1 — Service-Mode Design**:
  * Implement the `--service-mode` flag in `pi_lite_start.sh`.
  * Update `pi_server` (Rust core) to skip indexing if no `--root` is provided, starting cleanly in idle state.
* **Phase C — Workspace Attach Protocol**:
  * Implement the Unix socket communication parser to accept `ATTACH <path>` commands.
  * Add automatic workspace extraction within the Python MCP server `initialize` method.
* **Phase D — Dashboard Workspace Awareness**:
  * Style and implement the Neutral vs Attached UI states on `server.py` and the HTML dashboard.
* **Phase E — Generic Systemd Service Registration**:
  * Deploy the `pi-lite.service` unit to the user's systemd config.
  * Enable lingering via `loginctl enable-linger` to guarantee full, persistent background execution.

---

## 10. Explicit Non-Goals

The following boundaries are established to prevent scope creep:

* **No Option-Chain Ownership**: The `option-chain-app` is treated solely as an observed workspace, never as the owner or distributor of Pi Lite.
* **No Code Mutators**: Pi Lite will never write to or modify the codebase files of option-chain-app.
* **No Docker Sidecars**: We will not containerize the Pi Lite substrate alongside option-chain-app services. Pi Lite remains a host-level system diagnostics service.
* **No Implementation in this PR**: This PR serves exclusively to baseline the architectural document. No runtime scripts or binaries are modified.
