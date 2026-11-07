"""mcp_server.pytest_hook: Automated Pytest Telemetry Hook for Pi Lite.

Can be loaded via:
- pytest -p mcp_server.pytest_hook
- pytest_plugins = ["mcp_server.pytest_hook"] in conftest.py
- or via runner wrapper python -m mcp_server.runner pytest ...

Captures test counts (passed, failed, errors, skipped), duration, exit code,
and suites, automatically posting them to the Pi Lite ledger upon session completion.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import socket
import struct
import sys
import time
from typing import Any, Dict

logger = logging.getLogger("pi_lite.pytest_hook")

DEFAULT_SOCKET_PATHS = [
    os.environ.get("PI_LITE_SOCKET_PATH"),
    "/tmp/pi_lite_xray.sock",
    os.path.expanduser("~/.pi_lite/active.sock"),
    os.path.expanduser("~/.pi_lite/active_rpc.sock"),
]


def emit_test_telemetry_sync(payload: Dict[str, Any], workspace: Path) -> bool:
    """Emits test telemetry synchronously via Unix domain socket with fallback to local ledger append."""
    # 1. Try active Unix domain sockets
    for sp in DEFAULT_SOCKET_PATHS:
        if not sp or not os.path.exists(sp):
            continue
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2.0)
                s.connect(sp)
                req_data = json.dumps({
                    "id": 1,
                    "method": "record_outcome",
                    "params": payload,
                }).encode("utf-8")
                s.sendall(struct.pack(">I", len(req_data)) + req_data)

                # Read response length
                raw_len = s.recv(4)
                if raw_len and len(raw_len) == 4:
                    return True
        except Exception as e:
            logger.debug(f"Socket emission to {sp} failed: {e}")
            continue

    # 2. Fallback: Write directly to workspace .pi_lite/telemetry/tests_run.jsonl
    try:
        telemetry_dir = workspace / ".pi_lite" / "telemetry"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        log_file = telemetry_dir / "tests_run.jsonl"
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")
        return True
    except Exception as e:
        logger.debug(f"Local ledger write failed: {e}")
        return False


_SESSION_START_TIME: float = time.time()


def pytest_sessionstart(session):
    """Record session start timestamp."""
    global _SESSION_START_TIME
    _SESSION_START_TIME = time.time()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Pytest summary hook executed upon session termination."""
    try:
        passed = len(terminalreporter.stats.get("passed", []))
        failed = len(terminalreporter.stats.get("failed", []))
        errors = len(terminalreporter.stats.get("error", []))
        skipped = len(terminalreporter.stats.get("skipped", []))

        duration_ms = round((time.time() - _SESSION_START_TIME) * 1000, 2)

        test_success = (exitstatus == 0)

        # Collect affected test file paths (suites)
        suites_set = set()
        for cat in ("passed", "failed", "error", "skipped"):
            for rep in terminalreporter.stats.get(cat, []):
                nodeid = getattr(rep, "nodeid", "")
                if "::" in nodeid:
                    suites_set.add(nodeid.split("::")[0])
                elif nodeid:
                    suites_set.add(nodeid)

        workspace_root = Path(getattr(config, "rootpath", Path.cwd())).resolve()

        payload = {
            "event": "tests_run",
            "success": test_success,
            "agent": os.environ.get("PI_LITE_AGENT", "antigravity"),
            "task_id": os.environ.get("PI_LITE_TASK_ID"),
            "session_id": os.environ.get("PI_LITE_SESSION_ID"),
            "workspace": str(workspace_root),
            "intent": os.environ.get("PI_LITE_INTENT", "automated_pytest_execution"),
            "framework": "pytest",
            "command": " ".join(sys.argv),
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "skipped": skipped,
            "duration_ms": duration_ms,
            "exit_code": exitstatus,
            "suites": sorted(suites_set),
            "schema_version": "2",
            "provenance": "pytest_hook_automated",
        }

        emit_test_telemetry_sync(payload, workspace_root)
    except Exception:
        # Never break pytest execution if telemetry hook encounters an error
        pass
