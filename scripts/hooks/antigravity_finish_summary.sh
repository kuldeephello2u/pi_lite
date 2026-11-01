#!/usr/bin/env bash
# --- Pi-Lite: Antigravity Finish-Summary Hook ---
# Aggregates changed files, stale script alerts, architecture drift, and telemetry history,
# writing a compact summary to .pi_lite/reports/latest_agent_summary.md.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PI_LITE_HOME="$(cd "$SCRIPT_DIR/../.." && pwd)"
WORKSPACE_ROOT="${PI_LITE_ROOT:-$PWD}"
REPORT_DIR="$WORKSPACE_ROOT/.pi_lite/reports"

echo "🔄 [Pi-Lite Finish-Summary Hook] Compiling task execution summary..."

mkdir -p "$REPORT_DIR"

# 1. Capture changed files using git
changed_files=""
if git -C "$WORKSPACE_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  changed_files=$(git -C "$WORKSPACE_ROOT" status --short || true)
fi

if [[ -z "$changed_files" ]]; then
  changed_files="No uncommitted changes in workspace."
fi

# Export variables for safe Python access without bash expansion collisions
export CHANGED_FILES="$changed_files"
export PI_LITE_HOME="$PI_LITE_HOME"
export WORKSPACE_ROOT="$WORKSPACE_ROOT"

# 2. Run offline/online collectors via Python using safe single-quoted block
python3 -c '
import sys, os, json, datetime
sys.path.append(os.environ["PI_LITE_HOME"])

from mcp_server.stale_script_expert import StaleScriptExpert
import urllib.request

workspace_root = os.environ["WORKSPACE_ROOT"]
pi_lite_home = os.environ["PI_LITE_HOME"]
changed_files = os.environ["CHANGED_FILES"]
report_path = os.path.join(workspace_root, ".pi_lite", "reports", "latest_agent_summary.md")

# A. Collect stale scripts
try:
    stale_warnings = StaleScriptExpert(workspace_root).scan_scripts()
    stale_md = "\n".join([f"- 🚨 `{w.filepath}:{w.line_number}` [{w.rule_id}]: {w.description} (Suggested: {w.suggested_action})" for w in stale_warnings])
except Exception as e:
    stale_md = f"Error scanning stale scripts: {e}"
if not stale_md:
    stale_md = "✅ No stale script or test loop contention alerts detected."

# B. Collect architecture violations using check_architecture_invariants
import subprocess
try:
    proc = subprocess.run(
        [sys.executable, os.path.join(pi_lite_home, "scripts", "check_architecture_invariants.py")],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True
    )
    if proc.returncode == 0:
        arch_md = "✅ Architecture invariant check passed successfully."
    else:
        arch_md = "🚨 Invariant Violations:\n" + "\n".join([f"- {line}" for line in proc.stderr.splitlines() if line])
except Exception as e:
    arch_md = f"Error running architecture check: {e}"

# C. Try fetching dashboard summary details
pi_port = os.environ.get("PI_LITE_DASHBOARD_PORT", "8766")
dashboard_api = f"http://127.0.0.1:{pi_port}/api/summary"
dashboard_status = "Offline"
warnings_list = []
try:
    with urllib.request.urlopen(dashboard_api, timeout=1.5) as resp:
        summary_data = json.loads(resp.read().decode("utf-8"))
        dashboard_status = f"Running (http://localhost:{pi_port})"
        # Extract general dashboard warnings
        if isinstance(summary_data, dict):
            warnings_list = summary_data.get("warnings", [])
except Exception:
    pass

warnings_md = "\n".join([f"- ⚠️ {w}" for w in warnings_list])
if not warnings_md:
    warnings_md = "✅ No system or workspace warnings flagged."

# D. Write markdown report
timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

markdown_report = f"""# 🏛 Pi-Lite Task Execution Summary

*Generated on: {timestamp}*

---

## 📁 Workspace Changes
```
{changed_files}
```

---

## 🚨 Stale Script & Test Loop Contention Alerts
{stale_md}

---

## 🏛 Architectural Invariant Violations
{arch_md}

---

## 📡 General Warnings & Dashboard Status
*   **Dashboard Status**: `{dashboard_status}`

{warnings_md}

---
*Report compiled by Pi-Lite Antigravity Hooks integration.*
"""

with open(report_path, "w", encoding="utf-8") as f:
    f.write(markdown_report)

print(f"✅ Written summary report to {report_path}")
'

echo "✅ [Pi-Lite Finish-Summary Hook] Summary generation complete."
exit 0
