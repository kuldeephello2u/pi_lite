"""mcp_server.pytest_hook: Automated Pytest Telemetry Hook for Pi Lite.

Can be loaded via:
- pytest -p mcp_server.pytest_hook
- pytest_plugins = ["mcp_server.pytest_hook"] in conftest.py
- or via runner wrapper python -m pi_lite.runner pytest ...

Hardening invariants:
1. Pytest Immunity: Telemetry failures NEVER alter the pytest exit code or interrupt tests.
2. Deduplication & Traceability: Every payload carries a unique UUID event_id and ISO UTC timestamp.
3. Safe Append Concurrency: Local JSONL fallback uses fcntl.flock to prevent file interleaving/corruption.
4. Payload Bounding: Caps suites list to 500 items and command string to 4096 characters.
5. Strict Fallback Ordering: Successful socket delivery never writes duplicate events to local JSONL fallback.
"""
from __future__ import annotations

import datetime
import fcntl
import json
import logging
import os
from pathlib import Path
import socket
import struct
import sys
import time
from typing import Any, Dict
import uuid

logger = logging.getLogger("pi_lite.pytest_hook")

DEFAULT_SOCKET_PATHS = [
    os.environ.get("PI_LITE_SOCKET_PATH"),
    "/tmp/pi_lite_xray.sock",
    os.path.expanduser("~/.pi_lite/active.sock"),
    os.path.expanduser("~/.pi_lite/active_rpc.sock"),
]

MAX_SUITES_COUNT = 500
MAX_COMMAND_LEN = 4096


def emit_test_telemetry_sync(payload: Dict[str, Any], workspace: Path) -> bool:
    """Emits test telemetry synchronously via Unix domain socket with fallback to local ledger append.
    
    Guarantees:
    - Never raises uncaught exceptions.
    - If socket succeeds, does NOT double-write to local JSONL fallback.
    - If socket fails, falls back to local JSONL with advisory file locking.
    """
    try:
        # Guarantee UUID event_id and timestamp
        payload.setdefault("event_id", str(uuid.uuid4()))
        payload.setdefault("timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat())

        # 1. Try active Unix domain sockets
        socket_attempted = False
        for sp in DEFAULT_SOCKET_PATHS:
            if not sp or not os.path.exists(sp):
                continue
            socket_attempted = True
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

                    # Read 4-byte response length
                    raw_len = s.recv(4)
                    if raw_len and len(raw_len) == 4:
                        msg_len = struct.unpack(">I", raw_len)[0]
                        resp_bytes = b""
                        while len(resp_bytes) < msg_len:
                            chunk = s.recv(min(4096, msg_len - len(resp_bytes)))
                            if not chunk:
                                break
                            resp_bytes += chunk
                        if len(resp_bytes) == msg_len:
                            try:
                                ack = json.loads(resp_bytes.decode("utf-8"))
                                # Verify durable acknowledgement from receiver
                                if ack.get("status") in ("recorded", "ok", "success") or ack.get("success") is True or "result" in ack:
                                    # If receiver returns an event_id, verify it matches the submitted event_id
                                    if "event_id" in ack and ack["event_id"] != payload.get("event_id"):
                                        logger.warning(
                                            "Event ID mismatch in socket acknowledgement: expected %s, got %s",
                                            payload.get("event_id"), ack["event_id"],
                                        )
                                        continue
                                    return True
                                else:
                                    logger.warning("Socket receiver responded without positive acknowledgement: %s", ack)
                            except Exception as parse_err:
                                logger.warning("Failed to parse socket receiver acknowledgement: %s", parse_err)
            except Exception as e:
                logger.warning("Socket emission to %s failed: %s", sp, e)
                continue

        if socket_attempted:
            logger.warning("All active socket transports failed; engaging local workspace ledger fallback")

        # 2. Fallback: Write directly to workspace .pi_lite/telemetry/tests_run.jsonl with flock
        telemetry_dir = workspace / ".pi_lite" / "telemetry"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        log_file = telemetry_dir / "tests_run.jsonl"

        with open(log_file, "a", encoding="utf-8") as f:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                f.write(json.dumps(payload) + "\n")
                f.flush()
            finally:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        return True
    except Exception as e:
        logger.error("Local ledger fallback write failed: %s", e)
        return False


_SESSION_START_TIME: float = time.time()


def pytest_sessionstart(session):
    """Record session start timestamp."""
    global _SESSION_START_TIME
    _SESSION_START_TIME = time.time()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Pytest summary hook executed upon session termination.
    
    Captures passed, failed, errors, skipped, exit codes, and suites.
    Strictly wrapped to ensure pytest exit code is never affected.
    """
    try:
        passed = len(terminalreporter.stats.get("passed", []))
        failed = len(terminalreporter.stats.get("failed", []))
        errors = len(terminalreporter.stats.get("error", []))
        skipped = len(terminalreporter.stats.get("skipped", []))

        duration_ms = round((time.time() - _SESSION_START_TIME) * 1000, 2)
        test_success = (exitstatus == 0)
        is_interrupted = (exitstatus == 2)

        # Inspect actual test reports to classify failure phase accurately
        collection_reports = [
            rep for rep in terminalreporter.stats.get("error", [])
            if getattr(rep, "when", "") == "collect"
        ]
        has_collection_errors = len(collection_reports) > 0

        failure_category = None
        if not test_success:
            if has_collection_errors:
                failure_category = "collection_failure"
            elif is_interrupted:
                failure_category = "interrupted"
            elif failed > 0:
                failure_category = "test_failure"
            elif exitstatus == 3:
                failure_category = "internal_error"
            elif exitstatus == 4:
                failure_category = "usage_error"
            elif exitstatus == 5:
                failure_category = "no_tests_collected"
            else:
                failure_category = "execution_error"

        # Collect affected test file paths (suites)
        suites_set = set()
        for cat in ("passed", "failed", "error", "skipped"):
            for rep in terminalreporter.stats.get(cat, []):
                nodeid = getattr(rep, "nodeid", "")
                if "::" in nodeid:
                    suites_set.add(nodeid.split("::")[0])
                elif nodeid:
                    suites_set.add(nodeid)

        suites_list = sorted(suites_set)
        suites_truncated = False
        if len(suites_list) > MAX_SUITES_COUNT:
            suites_list = suites_list[:MAX_SUITES_COUNT]
            suites_truncated = True

        raw_cmd = " ".join(sys.argv)
        if len(raw_cmd) > MAX_COMMAND_LEN:
            cmd = raw_cmd[:MAX_COMMAND_LEN] + "... [truncated]"
        else:
            cmd = raw_cmd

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
            "command": cmd,
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "skipped": skipped,
            "duration_ms": duration_ms,
            "exit_code": exitstatus,
            "interrupted": is_interrupted,
            "collection_errors": has_collection_errors,
            "failure_category": failure_category,
            "suites": suites_list,
            "schema_version": "2",
            "provenance": "pytest_hook_automated",
        }
        if suites_truncated:
            payload["suites_truncated"] = True

        emit_test_telemetry_sync(payload, workspace_root)
    except Exception as e:
        logger.debug("pytest_terminal_summary encountered exception: %s", e)
