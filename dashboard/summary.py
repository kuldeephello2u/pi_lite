#!/usr/bin/env python3
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import os

# Ensure pi_lite is in sys.path
pi_lite_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if pi_lite_dir not in sys.path:
    sys.path.append(pi_lite_dir)

ROOT = Path(os.environ.get("PI_LITE_ROOT", Path.cwd()))
BASE = ROOT / ".pi_lite"

LOGS = [
    BASE / "logs" / "current" / "mcp_tools.jsonl",
    BASE / "logs" / "mcp_tools.jsonl",
    BASE / "reports" / "mcp_tools.jsonl",
]

OUTCOMES = [
    BASE / "logs" / "current" / "agent_outcomes.jsonl",
    BASE / "logs" / "agent_outcomes.jsonl",
    BASE / "reports" / "agent_outcomes.jsonl",
]

TOOL_LATENCY_THRESHOLDS_MS = {
    "perceive": 100,
    "evaluate": 100,
    "simulate": 150,
    "set_branch": 100,
    "record_outcome": 100,
    "inspect_file": 250,
    "analyze_impact": 250,
    "get_operational_stats": 250,
    "status": 250,
    "check_architecture": 750,
    "scan_topology": 1500,
    "trace_service_flow": 1500,
}
DEFAULT_LATENCY_THRESHOLD_MS = 250
HOT_PATH_TOOLS = {"perceive", "evaluate", "simulate", "set_branch", "record_outcome"}
MIN_RATE_WARNING_CALLS = 5
TASK_LEVEL_OUTCOMES = {"task_started", "task_completed", "task_abandoned", "tests_run", "edit_completed", "commit_created"}
TOOL_LEVEL_OUTCOMES = {"used", "used_by_agent", "referenced", "followed_by_edit", "patch", "abandoned", "ignored", "not_used", "failed_task", "misleading"}
EMPTY_TOPOLOGY = {
    "root": str(ROOT),
    "services": [],
    "http_routes": [],
    "client_calls": [],
    "route_links": [],
    "proto_rpcs": [],
    "topics": [],
    "deployments": [],
    "api_schemas": [],
    "route_schemas": [],
    "websocket_messages": [],
    "file_facts": [],
    "file_facts_count": 0,
    "files_scanned": 0,
    "truncated": False,
}


def get_telemetry_logs():
    paths = list(LOGS)
    telemetry_root = BASE / "telemetry"
    if telemetry_root.exists():
        paths.extend(telemetry_root.glob("*/*/*/mcp_tools.jsonl"))
    return sorted(paths, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)


def get_outcome_logs():
    paths = list(OUTCOMES)
    telemetry_root = BASE / "telemetry"
    if telemetry_root.exists():
        paths.extend(telemetry_root.glob("*/*/*/agent_outcomes.jsonl"))
    return sorted(paths, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)


REPORTS = {
    "status": [BASE / "reports" / "latest_status.json"],
    "topology": [
        BASE / "reports" / "topology_full.json",
        BASE / "reports" / "latest_topology.json"
    ],
    "benchmark": [
        BASE / "reports" / "latest_benchmark.json",
        BASE / "reports" / "benchmark_latest.json",
    ],
    "verification": [
        BASE / "reports" / "verification_report.json",
        BASE / "reports" / "latest_verification.json",
    ],
    "heartbeat": [BASE / "reports" / "heartbeat.json"],
}


def parse_range_filter(range_name: str | None) -> str:
    if range_name in {"current_session", "today", "last_10m", "last_1h", "all_time"}:
        return range_name
    return "current_session"


def get_row_timestamp(row) -> datetime | None:
    ts = row.get("timestamp")
    if ts:
        try:
            if isinstance(ts, str):
                if ts.endswith("Z"):
                    ts = ts[:-1] + "+00:00"
                return datetime.fromisoformat(ts)
        except Exception:
            pass
    mtime = row.get("_source_mtime")
    if mtime is not None:
        try:
            return datetime.fromtimestamp(float(mtime), tz=timezone.utc)
        except Exception:
            pass
    return None


def classify_source(row) -> str:
    # 1. Direct fields indicating active identity
    agent = row.get("agent")
    if agent and "antigravity" in str(agent).lower():
        return "antigravity_mcp"
    
    cmd = row.get("cmd")
    if cmd and "antigravity" in str(cmd).lower():
        return "antigravity_mcp"
        
    command = row.get("command")
    if command and "antigravity" in str(command).lower():
        return "antigravity_mcp"
        
    source_field = row.get("source") or row.get("_source")
    if source_field and "antigravity" in str(source_field).lower():
        return "antigravity_mcp"
        
    ua = row.get("user_agent")
    if ua and "antigravity" in str(ua).lower():
        return "antigravity_mcp"

    caller = row.get("caller")
    if caller and "antigravity" in str(caller).lower():
        return "antigravity_mcp"

    client = row.get("client")
    if client and "antigravity" in str(client).lower():
        return "antigravity_mcp"

    # 2. Context dictionary direct caller fields only
    context = row.get("context")
    if isinstance(context, dict):
        for direct_field in ["agent", "source", "caller", "client", "user_agent", "command", "cmd", "caller_type"]:
            val = context.get(direct_field)
            if val and "antigravity" in str(val).lower():
                return "antigravity_mcp"

    tool = row.get("tool") or row.get("name")
    caller = row.get("caller")
    command = row.get("command")
    
    # cli_probe check
    if (caller and any(x in str(caller).lower() for x in ["rpc_probe", "cli", "pi_lite_ensure", "ensure"])) or \
       (command and any(x in str(command).lower() for x in ["rpc_probe", "cli", "pi_lite_ensure", "ensure"])):
        return "cli_probe"
    if tool == "status" and (caller and "rpc_probe" in str(caller)):
        return "cli_probe"
    if row.get("source") == "cli" or row.get("caller_type") == "cli":
        return "cli_probe"

    # dashboard_poll check
    _source = row.get("_source")
    request_path = row.get("request_path")
    if _source and "dashboard" in str(_source).lower():
        return "dashboard_poll"
    if request_path and any(p in str(request_path) for p in ["/api/summary", "/api/status", "/api/reboot"]):
        return "dashboard_poll"
    if caller and "dashboard" in str(caller).lower():
        return "dashboard_poll"

    # internal check
    if tool == "heartbeat" or row.get("event") == "heartbeat" or row.get("type") == "heartbeat":
        return "internal"
    if row.get("source") == "internal" or row.get("caller_type") == "internal":
        return "internal"
        
    return "unknown"


def filter_rows_by_range(rows, range_name, current_session_id=None):
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    filtered = []
    for r in rows:
        ts = get_row_timestamp(r)
        if not ts:
            if range_name == "all_time":
                filtered.append(r)
            continue
        
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
            
        if range_name == "current_session":
            ctx = r.get("context")
            row_sess_id = None
            if isinstance(ctx, dict):
                row_sess_id = ctx.get("session_id")
            if not row_sess_id:
                row_sess_id = r.get("session_id")
            
            if row_sess_id and current_session_id and row_sess_id == current_session_id:
                filtered.append(r)
        elif range_name == "today":
            if ts.date() == now.date():
                filtered.append(r)
        elif range_name == "last_10m":
            if ts >= now - timedelta(minutes=10):
                filtered.append(r)
        elif range_name == "last_1h":
            if ts >= now - timedelta(hours=1):
                filtered.append(r)
        elif range_name == "all_time":
            filtered.append(r)
    return filtered


def calculate_confidence(filtered_rows, outcomes, status_context) -> str:
    # 1. Direct MCP call check
    has_direct_mcp_call = any(classify_source(r) == "antigravity_mcp" for r in filtered_rows)
    if has_direct_mcp_call:
        return "high"
        
    # 2. Outcome check
    task_started = len([o for o in outcomes if o.get("event") == "task_started"])
    task_completed = len([o for o in outcomes if o.get("event") in {"task_completed", "completed"}])
    task_abandoned = len([o for o in outcomes if o.get("event") in {"task_abandoned", "abandoned"}])
    edit_completed = len([o for o in outcomes if o.get("event") == "edit_completed"])
    tests_run = len([o for o in outcomes if o.get("event") == "tests_run"])
    commit_created = len([o for o in outcomes if o.get("event") == "commit_created"])
    has_antigravity_outcome = (task_started > 0 or task_completed > 0 or task_abandoned > 0 or edit_completed > 0 or commit_created > 0)
    if has_antigravity_outcome:
        return "medium"
        
    # 3. Context check
    has_context_antigravity = False
    if isinstance(status_context, dict):
        for k, v in status_context.items():
            if "antigravity" in str(v).lower():
                has_context_antigravity = True
                break
    if not has_context_antigravity:
        for r in filtered_rows:
            ctx = r.get("context")
            if isinstance(ctx, dict):
                for k, v in ctx.items():
                    if "antigravity" in str(v).lower():
                        has_context_antigravity = True
                        break
                if has_context_antigravity:
                    break
            elif ctx and "antigravity" in str(ctx).lower():
                has_context_antigravity = True
                break
            for field in ["agent", "source", "_source", "caller", "client", "user_agent", "cmd", "command", "workspace", "root"]:
                val = r.get(field)
                if val and "antigravity" in str(val).lower():
                    has_context_antigravity = True
                    break
            if has_context_antigravity:
                break
                
    if has_context_antigravity:
        return "low"
        
    return "missing"


def load_workspace_feedback(root_dir: Path | None = None, repo_id: str | None = None, repo_role: str | None = None) -> dict:
    if root_dir is None:
        root_dir = ROOT
    filepath = root_dir / ".agents" / "PI_FEEDBACK.md"
    
    result = {
        "source_file": str(filepath),
        "exists": False,
        "count": 0,
        "entries": []
    }
    
    if not filepath.exists():
        return result
        
    result["exists"] = True
    try:
        content = filepath.read_text(encoding="utf-8")
    except Exception:
        return result
        
    entries = []
    
    # 1. Parse Table Rows
    # Table headers: | Date | Agent | Limitation / Issue Found | Context (File/Task) | Suggested Optimization |
    import re
    lines = content.splitlines()
    
    for line in lines:
        line_strip = line.strip()
        if not line_strip.startswith("|"):
            continue
            
        # Split row by '|' and strip columns
        cols = [c.strip() for c in line_strip.split("|")][1:-1]
        if len(cols) < 5:
            continue
            
        # Skip header and separator rows
        if cols[0].lower() == "date" or all(re.match(r'^:?-+:?$', c) for c in cols):
            continue
            
        date = cols[0]
        agent = cols[1]
        limitation = cols[2]
        context = cols[3]
        optimization = cols[4]
        
        # Check if the optimization suggests it is fixed/done
        is_fixed = "fixed" in optimization.lower() or "done" in optimization.lower() or "n/a" in optimization.lower()
        status = "done" if is_fixed else "open"
        
        entry = {
            "date": date,
            "workspace": root_dir.name,
            "title": f"Workspace Limitation: {limitation[:50]}...",
            "category": "limitation",
            "severity": "",
            "status": status,
            "source": agent,
            "summary": f"Limitation: {limitation}\nContext: {context}",
            "suggestion": optimization,
            "scope": "workspace",
            "source_file": str(filepath),
            "raw": line_strip,
            "repo_id": repo_id or root_dir.name,
            "repo_role": repo_role or "unknown"
        }
        entries.append(entry)
        
    # 2. Parse Checklist Items under '## 🛠️ Performance & Coverage Ideas'
    in_checklist = False
    for line in lines:
        line_strip = line.strip()
        if line_strip.startswith("## ") and "performance & coverage" in line_strip.lower():
            in_checklist = True
            continue
        elif line_strip.startswith("## "):
            in_checklist = False
            
        if in_checklist:
            match = re.match(r'^[-*]\s+\[([\sxX/\-])\]\s+(.*)', line_strip)
            if match:
                marker = match.group(1).lower()
                idea_text = match.group(2).strip()
                
                if marker == 'x':
                    status = "done"
                elif marker == '/':
                    status = "in progress"
                elif marker == '-':
                    status = "rejected"
                else:
                    status = "open"
                
                bold_match = re.match(r'^\*\*(.*?)\*\*:(.*)', idea_text)
                if bold_match:
                    title = bold_match.group(1).strip()
                    desc = bold_match.group(2).strip()
                else:
                    title = "Performance & Coverage Idea"
                    desc = idea_text
                    
                entry = {
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "workspace": root_dir.name,
                    "title": title,
                    "category": "performance_coverage",
                    "severity": "",
                    "status": status,
                    "source": "antigravity",
                    "summary": desc,
                    "suggestion": desc,
                    "scope": "workspace",
                    "source_file": str(filepath),
                    "raw": line_strip,
                    "repo_id": repo_id or root_dir.name,
                    "repo_role": repo_role or "unknown"
                }
                entries.append(entry)
            
    result["entries"] = entries
    result["count"] = len(entries)
    return result


def load_agent_feedback(filepath: str | None = None, repo_id: str | None = None, repo_role: str | None = None) -> dict:
    if filepath is None:
        pi_lite_root = Path(__file__).resolve().parent.parent
        filepath = str(pi_lite_root / "docs" / "experience" / "agent-feedback-log.md")
    
    path = Path(filepath)
    result = {
        "source_file": str(path),
        "exists": False,
        "count": 0,
        "entries": []
    }
    
    if not path.exists():
        return result
        
    result["exists"] = True
    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        return result
        
    sections = content.split("\n## ")
    if len(sections) == 1 and not content.startswith("## "):
        if content.startswith("## "):
            sections = [""] + content[3:].split("\n## ")
            
    entries = []
    
    for sec in sections[1:]:
        lines = sec.split("\n")
        header = lines[0].strip()
        
        parts = [p.strip() for p in header.split(" — ")]
        if len(parts) >= 3:
            date = parts[0]
            workspace = parts[1]
            title = " — ".join(parts[2:])
        elif len(parts) == 2:
            date = parts[0]
            workspace = "option-chain-app"
            title = parts[1]
        else:
            date = header
            workspace = ""
            title = header
            
        entry = {
            "date": date,
            "workspace": workspace,
            "title": title,
            "category": "",
            "severity": "",
            "status": "",
            "source": "",
            "summary": "",
            "suggestion": "",
            "scope": "global",
            "source_file": str(path),
            "raw": "## " + sec,
            "repo_id": repo_id or "pi_lite",
            "repo_role": repo_role or "telemetry-engine"
        }
        
        import re
        bold_blocks = {}
        current_key = None
        current_val_lines = []
        
        for line in lines[1:]:
            line_strip = line.strip()
            bold_match = re.match(r'^\*\*(.*?)\*\*:(.*)', line_strip)
            if bold_match:
                if current_key:
                    bold_blocks[current_key] = "\n".join(current_val_lines).strip()
                current_key = bold_match.group(1).strip().lower()
                inline_val = bold_match.group(2).strip()
                current_val_lines = [inline_val] if inline_val else []
            elif current_key:
                if re.match(r'^[-*]\s', line_strip):
                    if current_key:
                        bold_blocks[current_key] = "\n".join(current_val_lines).strip()
                        current_key = None
                        current_val_lines = []
                else:
                    current_val_lines.append(line)
        
        if current_key:
            bold_blocks[current_key] = "\n".join(current_val_lines).strip()
            
        if "impact" in bold_blocks:
            entry["severity"] = bold_blocks["impact"]
        if "proposed improvement" in bold_blocks:
            entry["suggestion"] = bold_blocks["proposed improvement"]
        if "status" in bold_blocks:
            entry["status"] = bold_blocks["status"]
        if "category" in bold_blocks:
            entry["category"] = bold_blocks["category"]
        if "friction observed" in bold_blocks:
            entry["summary"] = bold_blocks["friction observed"]
            
        # Parse bullet fields: - Key: Value
        for line in lines[1:]:
            line_strip = line.strip()
            if line_strip.startswith("- ") or line_strip.startswith("* "):
                bullet_content = line_strip[2:].strip()
                if ":" in bullet_content:
                    k, v = bullet_content.split(":", 1)
                    k_lower = k.strip().lower()
                    v_val = v.strip()
                    if k_lower == "severity":
                        entry["severity"] = v_val
                    elif k_lower == "suggestion":
                        entry["suggestion"] = v_val
                    elif k_lower in entry:
                        entry[k_lower] = v_val
                        
        entries.append(entry)
        
    result["entries"] = entries
    result["count"] = len(entries)
    return result


def load_all_agent_feedback(root_dir: Path | None = None) -> dict:
    from mcp_server.project_registry import ProjectRegistry
    registry = ProjectRegistry(root_dir)
    
    all_entries = []
    sources = {}
    total_count = 0
    
    # 1. Load global/pi-lite feedback from its natural file: docs/experience/agent-feedback-log.md
    pi_lite_repo = registry.repos.get("pi_lite")
    if pi_lite_repo:
        global_filepath = pi_lite_repo["path"] / "docs" / "experience" / "agent-feedback-log.md"
    else:
        global_filepath = Path(__file__).resolve().parent.parent / "docs" / "experience" / "agent-feedback-log.md"
        
    global_fb = load_agent_feedback(
        str(global_filepath) if global_filepath.exists() else None,
        repo_id="pi_lite",
        repo_role=pi_lite_repo["role"] if pi_lite_repo else "telemetry-engine"
    )
    sources["global"] = global_fb
    all_entries.extend(global_fb.get("entries", []))
    total_count += global_fb.get("count", 0)
    
    # 2. Load workspace feedback from each configured repository
    for r_id, r_info in registry.repos.items():
        fb = load_workspace_feedback(
            r_info["path"],
            repo_id=r_id,
            repo_role=r_info["role"]
        )
        sources[r_id] = fb
        all_entries.extend(fb.get("entries", []))
        total_count += fb.get("count", 0)
    
    import re
    def parse_date_key(e):
        d_str = e.get("date") or ""
        match = re.match(r'^(\d{4}-\d{2}-\d{2})', d_str)
        return match.group(1) if match else d_str
        
    try:
        all_entries.sort(key=parse_date_key, reverse=True)
    except Exception:
        pass
        
    open_count = len([e for e in all_entries if e.get("status", "").lower() in ("open", "observed", "accepted (moved to backlog)", "accepted")])
    
    return {
        "sources": sources,
        "total_count": total_count,
        "open_count": open_count,
        "latest": all_entries[:5],
        "all_entries": all_entries
    }


def build_trust_summary(rows, filtered_rows, outcomes, filtered_outcomes, status_context, range_name):
    # 1. Compute trust state for range-filtered rows (active selection)
    source_counts = {
        "antigravity_mcp": 0,
        "cli_probe": 0,
        "dashboard_poll": 0,
        "internal": 0,
        "unknown": 0
    }
    
    for r in filtered_rows:
        src = classify_source(r)
        if src in source_counts:
            source_counts[src] += 1
        else:
            source_counts["unknown"] += 1
            
    all_missing_attribution = len(filtered_rows) > 0 and all(
        not r.get("agent") and not r.get("context") and not r.get("cmd") and not r.get("source") and not r.get("user_agent")
        for r in filtered_rows
    )
    
    mcp_calls_count = len([r for r in filtered_rows if (r.get("tool") or r.get("name")) != "heartbeat"])
    
    if all_missing_attribution:
        range_state = "UNKNOWN"
    elif source_counts["antigravity_mcp"] > 0:
        range_state = "YES"
    elif mcp_calls_count > 0:
        range_state = "PARTIAL"
    else:
        range_state = "NO"

    # 2. Compute current session details and session ID
    current_session_id = ""
    active_root = str(ROOT)
    if isinstance(status_context, dict):
        current_session_id = status_context.get("session_id") or ""
        active_root = status_context.get("repo_root") or str(ROOT)

    # 3. Compute trust state for the current session specifically
    curr_rows = filter_rows_by_range(rows, "current_session", current_session_id=current_session_id)
    curr_outcomes = filter_rows_by_range(outcomes, "current_session", current_session_id=current_session_id)
    curr_source_counts = Counter(classify_source(r) for r in curr_rows)
    curr_mcp_calls = len([r for r in curr_rows if (r.get("tool") or r.get("name")) != "heartbeat"])
    curr_antigravity_mcp_calls = curr_source_counts["antigravity_mcp"]
    curr_all_missing = len(curr_rows) > 0 and all(
        not r.get("agent") and not r.get("context") and not r.get("cmd") and not r.get("source") and not r.get("user_agent")
        for r in curr_rows
    )
    if curr_all_missing:
        curr_state = "UNKNOWN"
    elif curr_antigravity_mcp_calls > 0:
        curr_state = "YES"
    elif curr_mcp_calls > 0:
        curr_state = "PARTIAL"
    else:
        curr_state = "NO"

    # 4. Compute trust state for all_time
    all_rows = filter_rows_by_range(rows, "all_time")
    all_source_counts = Counter(classify_source(r) for r in all_rows)
    all_mcp_calls = len([r for r in all_rows if (r.get("tool") or r.get("name")) != "heartbeat"])
    all_antigravity_mcp_calls = all_source_counts["antigravity_mcp"]
    all_missing_alltime = len(all_rows) > 0 and all(
        not r.get("agent") and not r.get("context") and not r.get("cmd") and not r.get("source") and not r.get("user_agent")
        for r in all_rows
    )
    if all_missing_alltime:
        all_state = "UNKNOWN"
    elif all_antigravity_mcp_calls > 0:
        all_state = "YES"
    elif all_mcp_calls > 0:
        all_state = "PARTIAL"
    else:
        all_state = "NO"

    # 5. Compute attribution confidence levels
    range_confidence = calculate_confidence(filtered_rows, filtered_outcomes, status_context)
    curr_confidence = calculate_confidence(curr_rows, curr_outcomes, status_context)
    all_confidence = calculate_confidence(all_rows, outcomes, status_context)

    # 6. Apply safeguards: YES should require high or medium attribution confidence.
    # Unknown context-only rows should not become YES.
    if range_state == "YES" and range_confidence not in {"high", "medium"}:
        range_state = "PARTIAL"
    if curr_state == "YES" and curr_confidence not in {"high", "medium"}:
        curr_state = "PARTIAL"
    if all_state == "YES" and all_confidence not in {"high", "medium"}:
        all_state = "PARTIAL"

    # 7. Resolve combination message logic
    if range_name == "all_time":
        agent_usage_state = all_state
        if all_state == "YES":
            agent_usage_message = "Historical usage proven."
        elif all_state == "PARTIAL":
            agent_usage_message = "Pi Lite has historical calls, but Antigravity-origin usage is not proven."
        elif all_state == "NO":
            agent_usage_message = "Pi Lite is running, but no historical MCP usage is recorded."
        else:
            agent_usage_message = "Pi Lite has historical telemetry, but source attribution is missing."
    else:
        # Range is current_session, today, last_10m, or last_1h
        agent_usage_state = range_state
        range_label = range_name.replace("_", " ")
        if range_state == "YES":
            agent_usage_message = f"Antigravity is using Pi Lite now ({source_counts['antigravity_mcp']} MCP calls in this {range_label})."
        elif range_state == "PARTIAL":
            if all_state == "YES":
                agent_usage_message = f"Historical Antigravity usage exists, but {range_label} usage is only partial."
            else:
                agent_usage_message = f"Pi Lite has calls, but Antigravity-origin usage is not proven in this {range_label}."
        elif range_state == "NO":
            if all_state == "YES":
                agent_usage_message = f"Historical Antigravity usage exists, but {range_label} has no usage."
            else:
                agent_usage_message = f"Pi Lite is running, but no MCP usage is recorded for this {range_label}."
        else: # UNKNOWN
            agent_usage_message = "Pi Lite has telemetry, but source attribution is missing."

    # 8. Retrieve timestamps of interest
    last_mcp_call_at = ""
    last_topology_scan_at = ""
    last_antigravity_call_at = ""
    
    for r in reversed(filtered_rows):
        ts = r.get("timestamp")
        if not ts:
            continue
        tool = r.get("tool") or r.get("name")
        src = classify_source(r)
        
        if not last_mcp_call_at and tool != "heartbeat":
            last_mcp_call_at = ts
        if not last_topology_scan_at and tool == "scan_topology":
            last_topology_scan_at = ts
        if not last_antigravity_call_at and src == "antigravity_mcp":
            last_antigravity_call_at = ts
            
    mcp_calls = len([r for r in filtered_rows if (r.get("tool") or r.get("name")) != "heartbeat"])
    scan_topology_calls = len([r for r in filtered_rows if (r.get("tool") or r.get("name")) == "scan_topology"])
    status_calls = len([r for r in filtered_rows if (r.get("tool") or r.get("name")) in {"status", "get_operational_stats"}])
    
    task_started = len([o for o in filtered_outcomes if o.get("event") == "task_started"])
    task_completed = len([o for o in filtered_outcomes if o.get("event") in {"task_completed", "completed"}])
    task_abandoned = len([o for o in filtered_outcomes if o.get("event") in {"task_abandoned", "abandoned"}])
    edit_completed = len([o for o in filtered_outcomes if o.get("event") == "edit_completed"])
    tests_run = len([o for o in filtered_outcomes if o.get("event") == "tests_run"])
    commit_created = len([o for o in filtered_outcomes if o.get("event") == "commit_created"])
        
    return {
        "range": range_name,
        "current_session_id": current_session_id,
        "active_root": active_root,
        "last_mcp_call_at": last_mcp_call_at,
        "last_topology_scan_at": last_topology_scan_at,
        "last_antigravity_call_at": last_antigravity_call_at,
        "last_dashboard_refresh_at": datetime.now(timezone.utc).isoformat(),
        "source_counts": source_counts,
        "agent_usage_state": agent_usage_state,
        "agent_usage_message": agent_usage_message,
        "attribution_confidence": range_confidence,
        "current_metrics": {
            "mcp_calls": mcp_calls,
            "scan_topology_calls": scan_topology_calls,
            "status_calls": status_calls,
            "task_started": task_started,
            "task_completed": task_completed,
            "task_abandoned": task_abandoned,
            "edit_completed": edit_completed,
            "tests_run": tests_run,
            "commit_created": commit_created
        }
    }


def read_json(path: Path):
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            value["_path"] = str(path)
            value["_mtime"] = path.stat().st_mtime
            value["_size_bytes"] = path.stat().st_size
        return value
    except Exception as exc:
        return {"_path": str(path), "error": str(exc)}


def first_json(paths):
    for path in paths:
        value = read_json(path)
        if value is not None:
            return value
    return None


def get_active_repo_root() -> Path:
    status_report = first_json(REPORTS.get("status", []))
    if isinstance(status_report, dict):
        context = status_report.get("context")
        if isinstance(context, dict):
            repo_root = context.get("repo_root")
            if repo_root:
                return Path(repo_root)
    return ROOT


def read_jsonl(path: Path):
    rows = []
    if not path.exists():
        return rows

    stat = path.stat()
    for line_no, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                row["_line"] = line_no
                row["_source"] = str(path)
                row["_source_mtime"] = stat.st_mtime
                rows.append(row)
        except json.JSONDecodeError:
            rows.append({"_line": line_no, "_source": str(path), "parse_error": True})

    return rows


def parse_ts(value):
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        if "+" in text:
            base, tz = text.split("+", 1)
            if "." in base:
                root, deco = base.split(".", 1)
                base = f"{root}.{deco[:6]}"
            text = f"{base}+{tz}"
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except Exception:
        return None


def percentile(values, pct):
    if not values:
        return 0.0
    values = sorted(values)
    idx = round((pct / 100) * (len(values) - 1))
    return float(values[idx])


def latency_threshold_for(tool: str) -> int:
    return TOOL_LATENCY_THRESHOLDS_MS.get(tool, DEFAULT_LATENCY_THRESHOLD_MS)


def effectiveness(tool, calls, failures, retries, avg_latency, abandoned, used, edits):
    if calls == 0:
        return "no data"

    failure_rate = failures / calls
    retry_rate = retries / calls
    abandon_rate = abandoned / calls
    latency_threshold = latency_threshold_for(tool)
    enough_samples = calls >= MIN_RATE_WARNING_CALLS

    if tool == "record_outcome":
        return "telemetry event recorded"
    if enough_samples and failure_rate > 0.10:
        return "needs attention: high failure rate"
    if failures:
        return "early signal: failure observed"
    if tool in HOT_PATH_TOOLS and enough_samples and retry_rate > 0.25:
        return "needs attention: high retry loop"
    if tool in HOT_PATH_TOOLS and retries:
        return "early signal: retry observed"
    if enough_samples and abandon_rate > 0.25:
        return "needs attention: abandoned often"
    if abandoned:
        return "early signal: abandonment observed"
    if avg_latency > latency_threshold:
        return f"needs attention: slow over {latency_threshold}ms budget"
    if used or edits:
        return "useful signal observed"
    return "usage only; outcome signal missing"


def load_outcomes():
    rows = []
    sources = []
    for path in get_outcome_logs():
        data = read_jsonl(path)
        if data:
            rows.extend(data)
            sources.append(str(path))
    rows.sort(key=lambda r: str(r.get("timestamp", "")))
    return rows, sources


def outcome_kind(outcome):
    return str(outcome.get("event") or outcome.get("outcome") or "used").lower()


def outcome_applies(call, outcome):
    call_id = call.get("call_id") or call.get("id")
    outcome_call_id = outcome.get("call_id") or outcome.get("mcp_call_id")
    if call_id and outcome_call_id:
        return str(call_id) == str(outcome_call_id)

    tool = str(call.get("tool") or call.get("name") or "")
    outcome_tool = outcome.get("tool")
    if outcome_tool:
        return str(outcome_tool) == tool

    kind = outcome_kind(outcome)
    if kind in TASK_LEVEL_OUTCOMES:
        return False
    if kind not in TOOL_LEVEL_OUTCOMES:
        return False

    call_task = call.get("task_id")
    outcome_task = outcome.get("task_id")
    if call_task and outcome_task and str(call_task) != str(outcome_task):
        return False

    call_ts = parse_ts(call.get("timestamp"))
    outcome_ts = parse_ts(outcome.get("timestamp"))
    if call_ts and outcome_ts:
        delta = (outcome_ts - call_ts).total_seconds()
        return 0 <= delta <= int(outcome.get("window_seconds", 900))

    return False


def correlate_outcomes(calls, outcomes):
    enriched = []
    outcome_counts = Counter()
    for outcome in outcomes:
        outcome_counts[outcome_kind(outcome)] += 1

    for call in calls:
        row = dict(call)
        matches = [o for o in outcomes if outcome_applies(call, o)]
        for outcome in matches:
            kind = outcome_kind(outcome)
            if kind in {"used", "used_by_agent", "referenced"}:
                row["used_by_agent"] = True
            elif kind in {"followed_by_edit", "patch"}:
                row["followed_by_edit"] = True
                row["used_by_agent"] = True
            elif kind in {"abandoned", "ignored", "not_used"}:
                row["abandoned"] = True
            elif kind in {"failed_task", "misleading"}:
                row["abandoned"] = True
                row["outcome_failure"] = True
        row["outcome_count"] = len(matches)
        enriched.append(row)
    return enriched, dict(outcome_counts)


ALL_REGISTERED_TOOLS = {
    "inspect_file",
    "analyze_impact",
    "trace_dependencies",
    "status",
    "check_architecture",
    "scan_topology",
    "get_topology_summary",
    "trace_service_flow",
    "record_outcome",
    "task_started",
    "edit_completed",
    "tests_run",
    "commit_created",
    "task_abandoned",
    "reboot_bridge"
}


LIFECYCLE_TOOLS = {
    "initialize", 
    "initialized", 
    "ping", 
    "list_tools", 
    "list_prompts", 
    "list_resources", 
    "notifications/initialized"
}


def is_backfill_event(row: dict) -> bool:
    if not isinstance(row, dict):
        return False
    return (
        row.get("source") == "backfill" or 
        row.get("reconstructed") is True or 
        str(row.get("reconstructed")).lower() in {"true", "yes", "1"}
    )


def summarize_tools(rows):
    calls = Counter()
    failures = Counter()
    retries = Counter()
    abandoned = Counter()
    used = Counter()
    edits = Counter()
    latencies = defaultdict(list)
    backfill_latencies = defaultdict(list)
    previous = None

    for row in rows:
        tool = str(row.get("tool") or row.get("name") or "unknown")
        calls[tool] += 1
        if row.get("success") is False or row.get("error"):
            failures[tool] += 1
        
        is_bf = is_backfill_event(row)
        if is_bf:
            if isinstance(row.get("latency_ms"), (int, float)):
                backfill_latencies[tool].append(float(row["latency_ms"]))
        else:
            if isinstance(row.get("latency_ms"), (int, float)):
                latencies[tool].append(float(row["latency_ms"]))

        if previous == tool and tool != "record_outcome":
            retries[tool] += 1
        previous = tool
        if row.get("abandoned"):
            abandoned[tool] += 1
        if row.get("used_by_agent") or row.get("used_in_final_answer"):
            used[tool] += 1
        if row.get("followed_by_edit"):
            edits[tool] += 1

    result = []
    all_latencies = []
    
    # Union logged tools with registered tools to ensure complete listing
    all_tools = ALL_REGISTERED_TOOLS.union(calls.keys())
    
    for tool in sorted(all_tools):
        vals = latencies[tool]
        bf_vals = backfill_latencies[tool]
        all_latencies.extend(vals)
        
        if vals:
            avg = statistics.mean(vals)
            p95 = percentile(vals, 95)
            latency_type = "exact"
        elif bf_vals:
            avg = statistics.mean(bf_vals)
            p95 = percentile(bf_vals, 95)
            latency_type = "estimated"
        else:
            avg = 0.0
            p95 = 0.0
            latency_type = "unavailable"
            
        count = calls[tool]
        latency_budget_ms = latency_threshold_for(tool)
        is_lifecycle = tool in LIFECYCLE_TOOLS
        result.append({
            "tool": tool,
            "calls": count,
            "failures": failures[tool] if not is_lifecycle else 0,
            "failure_rate": round(failures[tool] / count, 4) if count > 0 and not is_lifecycle else 0.0,
            "retry_rate": round(retries[tool] / count, 4) if count > 0 else 0.0,
            "avg_latency_ms": round(avg, 3),
            "p95_latency_ms": round(p95, 3),
            "latency_type": latency_type,
            "latency_budget_ms": latency_budget_ms,
            "abandoned": abandoned[tool],
            "abandonment_rate": round(abandoned[tool] / count, 4) if count > 0 else 0.0,
            "used_followups": used[tool],
            "edit_followups": edits[tool],
            "is_lifecycle": is_lifecycle,
            "effectiveness_signal": "lifecycle event" if is_lifecycle else effectiveness(tool, count, failures[tool] if not is_lifecycle else 0, retries[tool], avg if latency_type == "exact" else 0.0, abandoned[tool], used[tool], edits[tool]),
        })

    return {
        "total_calls": sum(calls.values()),
        "tools": result,
        "aggregate": {
            "avg_latency_ms": round(statistics.mean(all_latencies), 3) if all_latencies else 0.0,
            "p95_latency_ms": round(percentile(all_latencies, 95), 3),
            "max_latency_ms": round(max(all_latencies), 3) if all_latencies else 0.0,
            "latency_samples": len(all_latencies),
        },
    }



MAX_FRESHNESS_WINDOW_SECONDS = 1800

def summarize_tasks(rows, outcomes):
    task_ids = set()
    pi_lite_task_ids = set()
    
    # Store all pi lite tool calls per task
    task_pi_lite_calls = defaultdict(list)
    for r in rows:
        tid = r.get("task_id")
        if tid:
            task_ids.add(tid)
            pi_lite_task_ids.add(tid)
            task_pi_lite_calls[tid].append(r)
            
    # Store all outcomes per task
    task_outcomes = defaultdict(list)
    for o in outcomes:
        tid = o.get("task_id")
        if tid:
            task_ids.add(tid)
            task_outcomes[tid].append(o)

    total_tasks = len(task_ids)
    tasks_using_pi_lite = len(pi_lite_task_ids)
    
    tasks_followed_by_edit = set()
    tasks_followed_by_commit = set()
    tasks_abandoned = set()
    
    protected_writes = set()
    unprotected_writes = set()
    non_compliant_sessions = []
    
    for tid, t_outcomes in task_outcomes.items():
        has_edit = False
        first_edit_ts = None
        
        for o in sorted(t_outcomes, key=lambda x: parse_ts(x.get("timestamp")) or datetime.min.replace(tzinfo=timezone.utc)):
            event = outcome_kind(o)
            if "edit" in event:
                tasks_followed_by_edit.add(tid)
                if not has_edit:
                    has_edit = True
                    first_edit_ts = parse_ts(o.get("timestamp"))
            if "commit" in event:
                tasks_followed_by_commit.add(tid)
            if "abandoned" in event:
                tasks_abandoned.add(tid)
                
        if has_edit:
            is_protected = False
            reason = "telemetry gap"
            calls = task_pi_lite_calls.get(tid, [])
            
            if not calls:
                reason = "agent bypass"
            else:
                if not first_edit_ts:
                    reason = "startup race / task_started missing"
                else:
                    valid_calls = []
                    for c in calls:
                        c_ts = parse_ts(c.get("timestamp"))
                        if c_ts and c_ts < first_edit_ts:
                            delta = (first_edit_ts - c_ts).total_seconds()
                            if 0 <= delta <= MAX_FRESHNESS_WINDOW_SECONDS:
                                valid_calls.append(c)
                    
                    if valid_calls:
                        is_protected = True
                    else:
                        old_calls = [c for c in calls if parse_ts(c.get("timestamp")) and parse_ts(c.get("timestamp")) < first_edit_ts]
                        if old_calls:
                            reason = "freshness violation"
                        else:
                            reason = "post-edit consultation"
            
            if is_protected:
                protected_writes.add(tid)
            else:
                unprotected_writes.add(tid)
                non_compliant_sessions.append({
                    "task": tid,
                    "consulted": False,
                    "reason": reason
                })

    task_initial_plans = defaultdict(set)
    task_final_plans = defaultdict(set)
    for o in outcomes:
        tid = o.get("task_id")
        if tid:
            init_p = o.get("initial_plan")
            if isinstance(init_p, list):
                task_initial_plans[tid].update(init_p)
            fin_p = o.get("final_plan")
            if isinstance(fin_p, list):
                task_final_plans[tid].update(fin_p)

    influence_scores = []
    expansions = []
    removals = []
    corrections = []
    for tid in task_ids:
        init_set = task_initial_plans.get(tid, set())
        fin_set = task_final_plans.get(tid, set())
        if fin_set or init_set:
            exp = len(fin_set - init_set)
            rem = len(init_set - fin_set)
            corr = len(init_set.intersection(fin_set))
            expansions.append(exp)
            removals.append(rem)
            corrections.append(corr)
    avg_dependency_discovery = statistics.mean(expansions) if expansions else 0.0
    avg_removal = statistics.mean(removals) if removals else 0.0
    avg_correction = statistics.mean(corrections) if corrections else 0.0

    tool_use_per_task = defaultdict(set)
    for r in rows:
        tid = r.get("task_id")
        tool = r.get("tool")
        if tid and tool:
            tool_use_per_task[tool].add(tid)
    top_tools = sorted(
        [{"tool": t, "tasks": len(tasks)} for t, tasks in tool_use_per_task.items()],
        key=lambda x: x["tasks"],
        reverse=True,
    )

    return {
        "total_tasks": total_tasks,
        "tasks_using_pi_lite": tasks_using_pi_lite,
        "pi_lite_usage_rate": round(tasks_using_pi_lite / total_tasks, 4) if total_tasks > 0 else 0,
        "avg_pi_lite_calls_per_task": round(len(rows) / tasks_using_pi_lite, 2) if tasks_using_pi_lite > 0 else 0,
        "tasks_followed_by_edit": len(tasks_followed_by_edit),
        "tasks_followed_by_commit": len(tasks_followed_by_commit),
        "tasks_abandoned_after_pi_lite": len(tasks_abandoned),
        "protected_writes": len(protected_writes),
        "unprotected_writes": len(unprotected_writes),
        "non_compliant_sessions": non_compliant_sessions,
        "dependency_discovery": round(avg_dependency_discovery, 2),
        "plan_removal": round(avg_removal, 2),
        "plan_correction": round(avg_correction, 2),
        "top_tools_by_task": top_tools[:5],
    }


def file_facts_count(topo):
    if not isinstance(topo, dict):
        return 0
    facts = topo.get("file_facts")
    if isinstance(facts, list):
        return len(facts)
    return int(topo.get("file_facts_count") or 0)


def summarize_route_links(topo):
    client_calls = topo.get("client_calls") if isinstance(topo, dict) else []
    route_links = topo.get("route_links") if isinstance(topo, dict) else []
    http_routes = topo.get("http_routes") if isinstance(topo, dict) else []
    client_calls = client_calls if isinstance(client_calls, list) else []
    route_links = route_links if isinstance(route_links, list) else []
    http_routes = http_routes if isinstance(http_routes, list) else []

    methods = Counter(str(link.get("client_method") or "UNKNOWN") for link in route_links if isinstance(link, dict))
    clients = Counter(str(call.get("service") or "unknown") for call in client_calls if isinstance(call, dict))
    servers = Counter(str(link.get("server_service") or "unknown") for link in route_links if isinstance(link, dict))
    websocket_links = [link for link in route_links if isinstance(link, dict) and str(link.get("client_method") or "").upper() == "WEBSOCKET"]

    examples = []
    for link in route_links[:10]:
        if not isinstance(link, dict):
            continue
        examples.append({
            "client": f"{link.get('client_method', 'ANY')} {link.get('client_path', '')}",
            "server": f"{link.get('server_method', 'ANY')} {link.get('server_path', '')}",
            "client_file": link.get("client_file"),
            "server_file": link.get("server_file"),
            "confidence": link.get("confidence"),
        })

    return {
        "client_calls": len(client_calls),
        "http_routes": len(http_routes),
        "api_schemas": topo.get("api_schemas", []),
        "route_schemas": topo.get("route_schemas", []),
        "websocket_messages": topo.get("websocket_messages", []),
        "route_links": len(route_links),
        "websocket_links": len(websocket_links),
        "methods": dict(sorted(methods.items())),
        "top_client_services": [{"service": service, "calls": count} for service, count in clients.most_common(5)],
        "top_server_services": [{"service": service, "links": count} for service, count in servers.most_common(5)],
        "file_facts": file_facts_count(topo),
        "examples": examples,
    }


def detect_mock_signals(rows, outcomes, reports):
    signals = []
    if any("sample" in str(r.get("_source", "")).lower() or "mock" in str(r.get("_source", "")).lower() for r in rows + outcomes):
        signals.append("source path contains sample/mock")
    if rows and all(float(r.get("latency_ms", 0) or 0) == 0 for r in rows):
        signals.append("all tool latencies are zero")
    status = reports.get("status") or {}
    if status and status.get("uptime_seconds") == 0 and rows:
        signals.append("status uptime is zero despite active logs")
    return signals


def build_provenance(rows, outcomes, sources, outcome_sources, reports):
    report_sources = {name: data.get("_path") if isinstance(data, dict) else None for name, data in reports.items()}
    mock_signals = detect_mock_signals(rows, outcomes, reports)
    return {
        "base_dir": str(BASE),
        "tool_log_sources": sources,
        "outcome_sources": outcome_sources,
        "report_sources": report_sources,
        "tool_log_rows": len(rows),
        "outcome_rows": len(outcomes),
        "mock_or_seeded_signals": mock_signals,
        "data_confidence": "suspect" if mock_signals else ("live" if sources else "missing"),
    }


def prune_topology_payload(topology, include_file_facts=False):
    if not isinstance(topology, dict):
        return dict(EMPTY_TOPOLOGY)
    pruned = dict(topology)
    count = file_facts_count(pruned)
    pruned["file_facts_count"] = count
    if not include_file_facts:
        pruned.pop("file_facts", None)
    return pruned


def prune_reports_payload(reports, include_file_facts=False):
    pruned = {}
    for name, value in reports.items():
        if isinstance(value, dict):
            copy = dict(value)
            if isinstance(copy.get("topology"), dict):
                copy["topology"] = prune_topology_payload(copy["topology"], include_file_facts=include_file_facts)
            pruned[name] = copy
        else:
            pruned[name] = value
    return pruned


def topology_from_reports(reports, include_file_facts=False):
    topo_report = reports.get("topology")
    if isinstance(topo_report, dict) and isinstance(topo_report.get("topology"), dict):
        topology = dict(EMPTY_TOPOLOGY)
        topology.update(topo_report["topology"])
        return prune_topology_payload(topology, include_file_facts=include_file_facts)
    status = reports.get("status")
    if isinstance(status, dict) and isinstance(status.get("topology"), dict):
        topology = dict(EMPTY_TOPOLOGY)
        topology.update(status["topology"])
        return prune_topology_payload(topology, include_file_facts=include_file_facts)
    return prune_topology_payload(dict(EMPTY_TOPOLOGY), include_file_facts=include_file_facts)


def filter_file_facts(facts, service=None, file=None):
    if not isinstance(facts, list):
        return []
    service_q = str(service).lower() if service else None
    file_q = str(file).lower() if file else None
    out = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        if service_q and service_q not in str(fact.get("service", "")).lower():
            continue
        if file_q and file_q not in str(fact.get("file", "")).lower():
            continue
        out.append(fact)
    return out


def build_file_facts(service=None, file=None):
    reports = {name: first_json(paths) for name, paths in REPORTS.items()}
    topology = topology_from_reports(reports, include_file_facts=True)
    facts = filter_file_facts(topology.get("file_facts", []), service=service, file=file)
    return {
        "root": str(ROOT),
        "count": len(facts),
        "total_file_facts": file_facts_count(topology),
        "service": service,
        "file": file,
        "file_facts": facts,
    }


def get_base_summary_cache_path() -> Path:
    return BASE / "reports" / "base_summary_cache.json"

def is_cache_valid(cache_path: Path) -> bool:
    if not cache_path.exists():
        return False
    try:
        cache_mtime = cache_path.stat().st_mtime
    except Exception:
        return False
    
    # Check if any telemetry log file is newer than the cache
    for path in get_telemetry_logs():
        try:
            if path.exists() and path.stat().st_mtime > cache_mtime:
                return False
        except Exception:
            pass
            
    # Check if any outcome log file is newer than the cache
    for path in get_outcome_logs():
        try:
            if path.exists() and path.stat().st_mtime > cache_mtime:
                return False
        except Exception:
            pass
            
    # Check if any report file is newer than the cache
    for name, paths in REPORTS.items():
        for path in paths:
            try:
                if path.exists() and path.stat().st_mtime > cache_mtime:
                    return False
            except Exception:
                pass
                
    return True

def archive_old_telemetry(max_hot_days=14):
    telemetry_root = BASE / "telemetry"
    if not telemetry_root.exists():
        return
    
    archive_root = BASE / "archive"
    from datetime import datetime, timedelta
    cutoff = datetime.now() - timedelta(days=max_hot_days)
    
    # Iterate through BASE / telemetry / <repo_name> / <date>
    for repo_dir in telemetry_root.iterdir():
        if not repo_dir.is_dir():
            continue
        for date_dir in repo_dir.iterdir():
            if not date_dir.is_dir():
                continue
            # Try to parse folder name as date YYYY-MM-DD
            try:
                folder_date = datetime.strptime(date_dir.name, "%Y-%m-%d")
            except ValueError:
                continue
                
            if folder_date < cutoff:
                # Move this directory to archive
                target_dir = archive_root / repo_dir.name / date_dir.name
                try:
                    target_dir.parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    if target_dir.exists():
                        shutil.rmtree(target_dir)
                    shutil.move(str(date_dir), str(target_dir))
                except Exception as e:
                    pass

def build_raw_base_summary(include_file_facts=False):
    # Run automatic archival of telemetry older than 14 days
    archive_old_telemetry(max_hot_days=14)

    rows = []
    sources = []
    for path in get_telemetry_logs():
        data = read_jsonl(path)
        if data:
            rows.extend(data)
            sources.append(str(path))

    rows.sort(key=lambda r: str(r.get("timestamp", "")))
    outcomes, outcome_sources = load_outcomes()
    raw_reports = {name: first_json(paths) for name, paths in REPORTS.items()}
    
    # NEW CODE: Override raw_reports["status"] with live CBM data
    try:
        import time
        from mcp_server.cbm_client import CBMClient
        import asyncio
        client = CBMClient()
        active_root = get_active_repo_root()
        project_name = str(active_root).replace("/", "-").strip("-")
        cbm_stats = asyncio.run(client.execute("index_status", {"project": project_name}))
        
        status_rep = raw_reports.get("status")
        if not isinstance(status_rep, dict):
            status_rep = {}
            raw_reports["status"] = status_rep
            
        if isinstance(cbm_stats, dict) and "nodes" in cbm_stats:
            status_rep["node_count"] = cbm_stats["nodes"]
            status_rep["edge_count"] = cbm_stats["edges"]
            status_rep["graph_nodes"] = cbm_stats["nodes"]
            status_rep["graph_edges"] = cbm_stats["edges"]
            status_rep["_mtime"] = time.time()
            if "topology" not in status_rep:
                status_rep["topology"] = {}
            status_rep["topology"]["files_scanned"] = 1
            status_rep["error"] = None
    except Exception as e:
        print(f"[CBM FALLBACK ERROR RAW] {e}")

    reports = prune_reports_payload(raw_reports, include_file_facts=include_file_facts)
    rows, outcome_counts = correlate_outcomes(rows, outcomes)
    tools = summarize_tools(rows)
    provenance = build_provenance(rows, outcomes, sources, outcome_sources, reports)
    topology = topology_from_reports(raw_reports, include_file_facts=include_file_facts)

    warnings = []
    if not sources:
        warnings.append("No MCP tool logs found. Pi Lite usage logging may not be enabled.")
    if tools["total_calls"] == 0:
        warnings.append("No tool-call activity recorded.")
    if sources and not outcome_sources:
        warnings.append("No agent outcome logs found. Tool usefulness is based on usage only, not edit/abandonment outcomes.")
    if provenance["mock_or_seeded_signals"]:
        warnings.append("Telemetry may include seeded/mock/test data: " + "; ".join(provenance["mock_or_seeded_signals"]))
    for tool in tools["tools"]:
        if tool["effectiveness_signal"].startswith("needs attention"):
            warnings.append(f"{tool['tool']}: {tool['effectiveness_signal']}")

    status_report = raw_reports.get("status") or {}
    heartbeat_report = raw_reports.get("heartbeat") or {}
    
    if heartbeat_report and status_report:
        hb_mtime = heartbeat_report.get("_mtime", 0)
        st_mtime = status_report.get("_mtime", 0)
        if hb_mtime > st_mtime:
            if "uptime_seconds" in heartbeat_report:
                status_report["uptime_seconds"] = heartbeat_report["uptime_seconds"]
            if "ready" in heartbeat_report:
                status_report["ready"] = heartbeat_report["ready"]
                
    if "status" in reports and isinstance(reports["status"], dict):
        reports["status"]["uptime_seconds"] = status_report.get("uptime_seconds", 0)
        reports["status"]["ready"] = status_report.get("ready", False)
    context = status_report.get("context") if isinstance(status_report, dict) else None
    if not context and rows:
        for r in reversed(rows):
            if "context" in r:
                context = r["context"]
                break

    return {
        "rows": rows,
        "sources": sources,
        "outcomes": outcomes,
        "outcome_sources": outcome_sources,
        "outcome_counts": outcome_counts,
        "reports": reports,
        "tools": tools,
        "provenance": provenance,
        "topology": topology,
        "warnings": warnings,
        "context": context,
    }

def load_cached_base_summary(include_file_facts=False):
    cache_path = get_base_summary_cache_path()
    if is_cache_valid(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    base = build_raw_base_summary(include_file_facts=include_file_facts)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(base, f, indent=2)
    except Exception:
        pass
    return base

def build_summary(include_file_facts=False, range_name="current_session", source_filter="all", telemetry_filter="all"):
    base = load_cached_base_summary(include_file_facts=include_file_facts)
    rows = base["rows"]
    sources = base["sources"]
    outcomes = base["outcomes"]
    outcome_sources = base.get("outcome_sources") or []
    outcome_counts = base.get("outcome_counts") or {}
    reports = base["reports"]
    tools = base["tools"]
    provenance = base["provenance"]
    topology = base["topology"]
    warnings = list(base["warnings"])
    context = base["context"]

    rng = parse_range_filter(range_name)
    current_session_id = context.get("session_id") if isinstance(context, dict) else None

    # Filter rows and outcomes by time range
    range_filtered_rows = filter_rows_by_range(rows, rng, current_session_id=current_session_id)
    range_filtered_outcomes = filter_rows_by_range(outcomes, rng, current_session_id=current_session_id)

    # Apply telemetry_filter (live, backfill, all)
    if telemetry_filter == "live":
        range_filtered_rows = [r for r in range_filtered_rows if not is_backfill_event(r)]
        range_filtered_outcomes = [o for o in range_filtered_outcomes if not is_backfill_event(o)]
    elif telemetry_filter == "backfill":
        range_filtered_rows = [r for r in range_filtered_rows if is_backfill_event(r)]
        range_filtered_outcomes = [o for o in range_filtered_outcomes if is_backfill_event(o)]

    # Build trust summary using range-filtered data (before applying source filter)
    trust = build_trust_summary(rows, range_filtered_rows, outcomes, range_filtered_outcomes, context, rng)

    # Append validation state warnings to the warnings array
    if trust["agent_usage_state"] == "NO":
        warnings.append("Pi Lite is running, but no MCP usage is recorded for this filter.")
    elif trust["agent_usage_state"] == "PARTIAL":
        warnings.append("Pi Lite has calls, but Antigravity-origin usage is not proven.")
    elif trust["agent_usage_state"] == "UNKNOWN":
        warnings.append("Pi Lite has telemetry, but source attribution is missing.")

    # Add empty-session outcomes warning to ensure we never fake task counts
    if rng in {"current_session", "today"} and not range_filtered_outcomes:
        warnings.append("No agent task outcomes (started, completed, edited, committed) recorded in this session. Task-level telemetry is empty.")

    # Filter by source (if not "all")
    if source_filter and source_filter != "all":
        filtered_rows = [r for r in range_filtered_rows if classify_source(r) == source_filter]
        filtered_outcomes = [o for o in range_filtered_outcomes if classify_source(o) == source_filter]
    else:
        filtered_rows = list(range_filtered_rows)
        filtered_outcomes = list(range_filtered_outcomes)

    filtered_tool_usage = summarize_tools(filtered_rows)

    enriched_filtered_rows = []
    for r in filtered_rows:
        rc = dict(r)
        rc["source"] = classify_source(r)
        rc["counted_as_agent_usage"] = (rc["source"] == "antigravity_mcp")
        ctx = r.get("context")
        rc["session_id"] = (ctx.get("session_id") if isinstance(ctx, dict) else None) or r.get("session_id") or ""
        rc["root"] = (ctx.get("repo_root") if isinstance(ctx, dict) else None) or r.get("workspace") or ""
        rc["result"] = "success" if r.get("success") is not False else "failed"
        rc["cache_hit"] = r.get("cached") or False
        rc["latency"] = r.get("latency_ms") or 0.0
        enriched_filtered_rows.append(rc)

    repo_root_path = get_active_repo_root()
    from mcp_server.project_registry import ProjectRegistry
    registry = ProjectRegistry(repo_root_path)
    active_repo_id = os.environ.get("PI_LITE_ACTIVE_REPO") or repo_root_path.name
    
    # Load Business Logic Registry
    business_logic = {
        "concepts": [],
        "warnings": [],
        "version": "unknown",
        "project": "unknown"
    }
    try:
        import subprocess
        import json
        scanner_bin = Path(__file__).resolve().parents[1] / "pi_rust_tools" / "target" / "release" / "pi_rust_tools"
        if scanner_bin.exists():
            res = subprocess.run([str(scanner_bin), "scan-business-logic", "--target", str(repo_root_path)], capture_output=True, text=True)
            if res.stdout.strip():
                business_logic = json.loads(res.stdout)
                for w in business_logic.get("warnings", []):
                    warnings.append(f"BUSINESS LOGIC: {w}")
            else:
                warnings.append(f"BUSINESS LOGIC: Failed to run Rust tool: {res.stderr}")
        else:
            warnings.append("BUSINESS LOGIC: Rust tool missing.")
    except Exception as e:
        warnings.append(f"BUSINESS LOGIC: Failed to load registry: {e}")
    
    # Load Repository Hygiene Expert
    hygiene = {
        "summary": {
            "severity": "info",
            "findings_total": 0,
            "abi_impact": 0
        },
        "findings": []
    }
    try:
        from mcp_server.repository_hygiene_expert import RepositoryHygieneExpert
        hygiene_expert = RepositoryHygieneExpert(str(repo_root_path))
        hygiene = hygiene_expert.scan_hygiene()
        for f in hygiene.get("findings", []):
            warnings.append(f"HYGIENE: [{f['type'].upper()}] {f['file']} - Suggestion: {f['suggestion']}")
    except Exception as e:
        warnings.append(f"HYGIENE: Failed to run hygiene expert: {e}")
    
    agent_feedback = load_all_agent_feedback(repo_root_path)


    # Passive Stale Script & Test Warnings scan across each configured repository
    stale_script_alerts = []
    per_repo_stale_counts = {r_id: 0 for r_id in registry.repos}
    for r_id, r_info in registry.repos.items():
        try:
            from mcp_server.stale_script_expert import StaleScriptExpert
            expert = StaleScriptExpert(str(r_info["path"]))
            warnings_obj = expert.scan_scripts()
            for w in warnings_obj:
                w_dict = w.to_dict()
                w_dict["repo_id"] = r_id
                stale_script_alerts.append(w_dict)
                per_repo_stale_counts[r_id] = per_repo_stale_counts.get(r_id, 0) + 1
        except Exception:
            pass

    if stale_script_alerts:
        warnings.append(f"STALE SCRIPTS: {len(stale_script_alerts)} stale scripts or loop contention test issues detected in project.")

    # Calculate per-repo feedback counts
    per_repo_feedback_counts = {}
    sources_dict = agent_feedback.get("sources", {})
    for r_id in registry.repos:
        if r_id in sources_dict:
            per_repo_feedback_counts[r_id] = sources_dict[r_id].get("count", 0)
        else:
            per_repo_feedback_counts[r_id] = 0

    # Calculate per-repo telemetry counts
    per_repo_telemetry_counts = {r_id: 0 for r_id in registry.repos}
    for r in rows:
        ctx = r.get("context")
        w_root = (ctx.get("repo_root") if isinstance(ctx, dict) else None) or r.get("workspace") or ""
        if w_root:
            matched_repo_id = None
            try:
                w_path = Path(w_root).resolve()
                for r_id, r_info in registry.repos.items():
                    if r_info["path"].resolve() == w_path or r_info["path"].name == w_path.name:
                        matched_repo_id = r_id
                        break
            except Exception:
                pass
            if matched_repo_id:
                per_repo_telemetry_counts[matched_repo_id] = per_repo_telemetry_counts.get(matched_repo_id, 0) + 1

    project_summary = registry.get_project_summary(active_repo_id=active_repo_id)

    return {
        "root": str(ROOT),
        "context": context,
        "project": {
            "name": project_summary["project_name"],
            "primary_repo": project_summary["primary_repo"],
            "is_multi_repo": project_summary["is_multi_repo"],
            "active_repo": active_repo_id,
            "repos": project_summary["repos"],
            "per_repo_feedback_counts": per_repo_feedback_counts,
            "per_repo_stale_counts": per_repo_stale_counts,
            "per_repo_telemetry_counts": per_repo_telemetry_counts
        },
        "agent_feedback": agent_feedback,
        "business_logic": business_logic,
        "hygiene": hygiene,
        "stale_script_alerts": stale_script_alerts,
        "topology": topology,
        "route_link_summary": summarize_route_links(topology),
        "sources": sources,
        "outcome_sources": outcome_sources,
        "provenance": provenance,
        "outcomes": {"total": len(outcomes), "counts": outcome_counts},
        "antigravity": summarize_tasks(rows, outcomes),
        "reports": reports,
        "tool_usage": tools,
        "recent": rows[-100:],
        "recent_outcomes": outcomes[-100:],
        "warnings": warnings,
        "payload_control": {
            "file_facts_included": bool(include_file_facts),
            "file_facts_count": file_facts_count(topology),
            "file_facts_endpoint": "/api/file-facts",
        },
        # Filtered Telemetry Additions
        "trust": trust,
        "filtered_tool_usage": filtered_tool_usage,
        "filtered_recent": enriched_filtered_rows[-100:] if enriched_filtered_rows else [],
        "filtered_outcomes": filtered_outcomes[-100:] if filtered_outcomes else [],
        "filter_context": {
            "range": rng,
            "source": source_filter or "all",
            "telemetry_filter": telemetry_filter or "all",
        },
    }


def build_topology_summary() -> dict:
    import time
    status_report = first_json(REPORTS.get("status", []))
    if not isinstance(status_report, dict):
        status_report = {}
        
    context = status_report.get("context") or {}

    try:
        from mcp_server.cbm_client import CBMClient
        import asyncio
        client = CBMClient()
        active_root = str(context.get("repo_root") or get_active_repo_root())
        project_name = active_root.replace("/", "-").strip("-")
        cbm_stats = asyncio.run(client.execute("index_status", {"project": project_name}))
        if isinstance(cbm_stats, dict) and "nodes" in cbm_stats:
            status_report["node_count"] = cbm_stats["nodes"]
            status_report["edge_count"] = cbm_stats["edges"]
            status_report["_mtime"] = time.time()
            if "topology" not in status_report:
                status_report["topology"] = {}
            status_report["topology"]["files_scanned"] = 1
            status_report["error"] = None
    except Exception as e:
        print(f"[CBM FALLBACK ERROR] {e}")

    
    topo_report = first_json(REPORTS.get("topology", []))
    if isinstance(topo_report, dict) and isinstance(topo_report.get("topology"), dict):
        topology = topo_report["topology"]
        has_topology_object = True
    else:
        topology = status_report.get("topology") or {}
        has_topology_object = "topology" in status_report
    
    # Ready logic
    files_scanned = int(topology.get("files_scanned") or 0)
    has_status_report = bool(status_report.get("_path"))
    status_error = status_report.get("error")
    
    ready = False
    if has_status_report and not status_error and has_topology_object and files_scanned > 0:
        ready = True
        
    # Graph metrics
    nodes = int(status_report.get("node_count") or status_report.get("graph_nodes") or 0)
    edges = int(status_report.get("edge_count") or status_report.get("graph_edges") or 0)
    
    file_facts_count_val = file_facts_count(topology)
    
    # Routes
    http_routes = len(topology.get("http_routes") or [])
    client_calls = len(topology.get("client_calls") or [])
    route_links = len(topology.get("route_links") or [])
    websocket_links = len(topology.get("websocket_messages") or topology.get("websocket_links") or [])
    
    # Freshness
    mtime = status_report.get("_mtime")
    started_at = context.get("started_at") or ""
    
    last_status_at_str = ""
    age_seconds = 999999
    if mtime:
        last_status_at_str = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()
        age_seconds = max(0, int(time.time() - mtime))
    
    last_scan_at_str = started_at
            
    active_root = str(context.get("repo_root") or ROOT)
    project = str(context.get("project_name") or active_root.split("/")[-1])
    session_id = str(context.get("session_id") or "")
    generation_id = str(status_report.get("graph_version") or "")
    
    return {
      "status": "ok",
      "ready": ready,
      "active_root": active_root,
      "project": project,
      "session_id": session_id,
      "generation_id": generation_id,
      "graph": {
        "nodes": nodes,
        "edges": edges,
        "files_scanned": files_scanned,
        "file_facts_count": file_facts_count_val
      },
      "routes": {
        "http_routes": http_routes,
        "client_calls": client_calls,
        "route_links": route_links,
        "websocket_links": websocket_links
      },
      "freshness": {
        "last_scan_at": last_scan_at_str or started_at or last_status_at_str,
        "last_status_at": last_status_at_str or started_at,
        "age_seconds": age_seconds,
        "cache_hit": True
      },
      "dashboard": f"http://localhost:{os.environ.get('PI_LITE_DASHBOARD_PORT', '8766')}"
    }


if __name__ == "__main__":
    print(json.dumps(build_summary(), indent=2, sort_keys=True))

