#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Any

def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return records

def generate_report(workspace_root: str):
    root = Path(workspace_root)
    telemetry_dir = root / ".pi_lite" / "telemetry"
    
    if not telemetry_dir.exists():
        print(f"No telemetry found at {telemetry_dir}")
        return
        
    outcomes = []
    tools = []
    
    # Recursively find telemetry for all dates
    for path in telemetry_dir.rglob("agent_outcomes.jsonl"):
        outcomes.extend(load_jsonl(path))
        
    for path in telemetry_dir.rglob("mcp_tools.jsonl"):
        tools.extend(load_jsonl(path))

    # Group by task_id
    sessions = defaultdict(lambda: {"task": "Unknown", "queries": [], "files_changed": 0, "consulted_before_edit": False, "edit_occurred": False})
    
    for outcome in sorted(outcomes, key=lambda x: x.get("timestamp", "")):
        task_id = outcome.get("task_id")
        if not task_id:
            continue
            
        event = outcome.get("event")
        if event == "task_started":
            sessions[task_id]["task"] = outcome.get("intent", "Unknown task")
        elif event == "edit_completed":
            sessions[task_id]["edit_occurred"] = True
            sessions[task_id]["files_changed"] = outcome.get("files_changed", 1)

    for tool in sorted(tools, key=lambda x: x.get("timestamp", "")):
        task_id = tool.get("task_id")
        if not task_id:
            continue
            
        # Ignore record_outcome, task_started, edit_completed, tests_run as they are lifecycle events
        if tool.get("tool") not in ["record_outcome", "task_started", "edit_completed", "tests_run", "task_abandoned"]:
            sessions[task_id]["queries"].append(tool.get("tool"))

    for task_id, session in sessions.items():
        if len(session["queries"]) > 0:
            session["consulted_before_edit"] = True

    # Output Report
    print("=== Pi Lite Certification Harness ===")
    print("Evidence of Consultation Report\n")
    
    valid_sessions = [s for s in sessions.values() if s["edit_occurred"]]
    if not valid_sessions:
        print("No edit sessions found.")
        return

    consulted_sessions = [s for s in valid_sessions if s["consulted_before_edit"]]
    consultation_rate = (len(consulted_sessions) / len(valid_sessions)) * 100
    
    print(f"Total Edit Sessions: {len(valid_sessions)}")
    print(f"Consultation Rate:   {consultation_rate:.1f}%")
    print("-" * 40)
    
    for s in valid_sessions:
        print(json.dumps({
            "task": s["task"],
            "queries": list(set(s["queries"])), # Deduplicate tools
            "files_changed": s["files_changed"],
            "consulted_before_edit": s["consulted_before_edit"]
        }, indent=2))

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate Evidence of Consultation report")
    parser.add_argument("--root", required=True, help="Path to workspace root")
    args = parser.parse_args()
    generate_report(args.root)
