"""pi_lite.runner: Canonical Top-Level CLI Runner for Automated Test Execution & Telemetry.

Primary executable entry point:
    python3 -m pi_lite.runner pytest [args...]

Backed by mcp_server.runner.
"""
from __future__ import annotations

import sys
from mcp_server.runner import main

if __name__ == "__main__":
    sys.exit(main())
