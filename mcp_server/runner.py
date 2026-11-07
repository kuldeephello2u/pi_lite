"""mcp_server.runner: Unified Test & Telemetry Execution Runner for Pi Lite.

Usage:
    python3 -m mcp_server.runner pytest [args...]
    python3 -m pi_lite.runner pytest [args...]

Features:
1. Runs commands with live terminal streaming (zero buffering delay).
2. Automatically injects the Pi Lite pytest telemetry hook (mcp_server.pytest_hook).
3. Guarantees structured tests_run telemetry recording upon exit, even on test failures.
4. Preserves process exit codes accurately.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

from mcp_server.pytest_hook import emit_test_telemetry_sync


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("Usage: python3 -m mcp_server.runner <test_command> [args...]")
        print("Example: python3 -m mcp_server.runner pytest tests/ -v")
        return 1

    cmd = list(args)
    cwd = Path.cwd().resolve()

    # If invoking pytest, automatically inject the Pi Lite pytest hook if not present
    is_pytest = any("pytest" in arg for arg in cmd[:2])
    if is_pytest:
        if "-p" not in cmd and "--override-ini" not in cmd:
            # Insert hook argument right after 'pytest' or command executable
            cmd.insert(1, "-p")
            cmd.insert(2, "mcp_server.pytest_hook")

    start_time = time.time()
    exit_code = 0
    try:
        proc = subprocess.run(cmd, cwd=str(cwd))
        exit_code = proc.returncode
    except KeyboardInterrupt:
        exit_code = 130
    except Exception as e:
        print(f"[pi_lite.runner] Execution error: {e}", file=sys.stderr)
        exit_code = 1
    finally:
        duration_ms = round((time.time() - start_time) * 1000, 2)
        # If pytest was NOT used, emit fallback telemetry for non-pytest test commands
        if not is_pytest:
            payload = {
                "event": "tests_run",
                "success": (exit_code == 0),
                "agent": os.environ.get("PI_LITE_AGENT", "antigravity"),
                "task_id": os.environ.get("PI_LITE_TASK_ID"),
                "session_id": os.environ.get("PI_LITE_SESSION_ID"),
                "workspace": str(cwd),
                "intent": os.environ.get("PI_LITE_INTENT", "automated_command_execution"),
                "framework": "cli_runner",
                "command": " ".join(args),
                "passed": 1 if exit_code == 0 else 0,
                "failed": 0 if exit_code == 0 else 1,
                "duration_ms": duration_ms,
                "exit_code": exit_code,
                "interrupted": exit_code in (130, 2),
                "schema_version": "2",
                "provenance": "cli_runner_automated",
            }
            emit_test_telemetry_sync(payload, cwd)

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
