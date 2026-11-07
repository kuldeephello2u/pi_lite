"""pi_lite.runner: Unified Test & Telemetry Execution Runner alias."""
from __future__ import annotations

import sys
from mcp_server.runner import main

if __name__ == "__main__":
    sys.exit(main())
