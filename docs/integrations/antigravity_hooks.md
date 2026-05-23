# Integration Guide: Antigravity JSON Hooks with Pi-Lite

Pi-Lite supports seamless integration with agent automation layers using native JSON hooks. By wiring up hooks to key workspace events, agents passively register their telemetry, query architectural impact, scan for stale scripts, and generate durable execution summaries.

## The Hook Lifecycle

```mermaid
sequenceDiagram
    participant Agent as Antigravity Agent
    participant PreEdit as pre-edit hook
    participant PreCommit as pre-commit hook
    participant AfterTests as after-tests hook
    participant Finish as finish-summary hook
    participant PiLite as Pi-Lite Substrate

    Agent->>PreEdit: trigger before edit
    PreEdit->>PiLite: inspect_file & record telemetry
    Agent->>Agent: perform file edits
    Agent->>PreCommit: trigger before commit
    PreCommit->>PiLite: scan_stale_scripts & check_architecture
    Agent->>Agent: execute test suite
    Agent->>AfterTests: trigger after tests
    AfterTests->>PiLite: record tests_run telemetry
    Agent->>Finish: trigger after task completion
    Finish->>PiLite: generate task summary
```

---

## 1. Registering Hooks in `hooks.json`

Create or append these commands to your agent's workspace configuration (e.g. `examples/antigravity/hooks.json`):

```json
{
  "hooks": {
    "pre-edit": "bash scripts/hooks/antigravity_pre_edit.sh",
    "pre-commit": "bash scripts/hooks/antigravity_pre_commit.sh",
    "after-tests": "bash scripts/hooks/antigravity_after_tests.sh",
    "finish-summary": "bash scripts/hooks/antigravity_finish_summary.sh"
  }
}
```

---

## 2. Detailed Hook Specifications

### A. Pre-Edit (`antigravity_pre_edit.sh`)
*   **Trigger**: Just before the agent makes any modifications to codebase files.
*   **Action**: Analyzes targeted/dirty files for structural facts and logs the start of editing context.
*   **Signal**: Records the `pre_edit_context_collected` event.

### B. Pre-Commit (`antigravity_pre_commit.sh`)
*   **Trigger**: Just before staging and committing code modifications.
*   **Action**: Validates high-level architecture invariants, checks for deprecated imports, scans for loop contention in tests, and ensures no stale references exist.
*   **Enforcement**: 100% passive by default. You can enforce hard blocking by setting `PI_LITE_HOOK_STRICT=true`.

### C. After-Tests (`antigravity_after_tests.sh`)
*   **Trigger**: Immediately following the execution of automated unit/integration tests.
*   **Action**: Extracts pass/fail counts and registers the exact live test telemetry.

### D. Finish-Summary (`antigravity_finish_summary.sh`)
*   **Trigger**: At the absolute end of the developer task.
*   **Action**: Queries the active repo status and writes a structured markdown summary to `.pi_lite/reports/latest_agent_summary.md`.

---

## 3. Passive Warning & Strict Mode

Pi-Lite operates strictly as an **observability and warning provider**. Detections do not block workflows by default:
*   **Passive Mode (Default)**: Detections are logged to the console and updated on the dashboard. Hook scripts exit `0` cleanly.
*   **Strict Mode**: Run with `PI_LITE_HOOK_STRICT=true` to force hook scripts to exit `1` if any critical architectural warnings or stale script violations are detected.
