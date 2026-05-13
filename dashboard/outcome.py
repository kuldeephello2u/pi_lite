#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

VALID_EVENTS = {
    "used",
    "referenced",
    "edit",
    "patch",
    "commit",
    "abandoned",
    "ignored",
    "not_used",
    "failed_task",
    "misleading",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Append a Pi Lite agent outcome event")
    parser.add_argument("event", choices=sorted(VALID_EVENTS))
    parser.add_argument("--tool", default=None)
    parser.add_argument("--call-id", default=None)
    parser.add_argument("--file", default=None)
    parser.add_argument("--summary", default="")
    parser.add_argument("--window-seconds", type=int, default=900)
    parser.add_argument("--base-dir", default=".pi_lite")
    args = parser.parse_args()

    base = Path(args.base_dir)
    log_dir = base / "logs" / "current"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "agent_outcomes.jsonl"

    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": args.event,
        "tool": args.tool,
        "call_id": args.call_id,
        "file": args.file,
        "summary": args.summary,
        "window_seconds": args.window_seconds,
    }
    event = {k: v for k, v in event.items() if v is not None and v != ""}

    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, sort_keys=True) + "\n")

    print(json.dumps({"written": str(path), "event": event}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
