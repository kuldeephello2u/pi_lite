#!/usr/bin/env python3
import os
import sys
import json
from datetime import datetime, timezone
from pathlib import Path

# Add project root to sys.path to enable loading pi_lite modules
PI_LITE_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if PI_LITE_ROOT not in sys.path:
    sys.path.insert(0, PI_LITE_ROOT)

from mcp_server.project_registry import ProjectRegistry
from dashboard.summary import build_summary, get_active_repo_root, is_backfill_event

def run_daily_digest():
    env_root = os.environ.get("PI_LITE_ROOT")
    repo_root = Path(env_root) if env_root else get_active_repo_root()
    registry = ProjectRegistry(repo_root)
    active_repo_id = os.environ.get("PI_LITE_ACTIVE_REPO") or repo_root.name

    # Build the core summary using range_name="all_time" to cover all logs
    summary = build_summary(range_name="all_time")

    # 1. Telemetry live vs backfill counts
    recent_events = summary.get("recent", [])
    # Let's count from all historical rows in the logs
    all_rows = []
    from dashboard.summary import get_telemetry_logs, read_jsonl
    for path in get_telemetry_logs():
        data = read_jsonl(path)
        if data:
            all_rows.extend(data)

    total_telemetry = len(all_rows)
    backfill_count = sum(1 for r in all_rows if is_backfill_event(r))
    live_count = total_telemetry - backfill_count

    # 2. Feedback status breakdown
    feedback = summary.get("agent_feedback", {})
    all_feedback_entries = feedback.get("all_entries", [])
    
    feedback_counts = {
        "total": len(all_feedback_entries),
        "open": 0,
        "in_progress": 0,
        "rejected": 0,
        "done": 0
    }
    for fb in all_feedback_entries:
        status = fb.get("status", "open").lower().strip()
        if status in {"open", "active"}:
            feedback_counts["open"] += 1
        elif status in {"in_progress", "in progress", "started"}:
            feedback_counts["in_progress"] += 1
        elif status in {"rejected", "discarded"}:
            feedback_counts["rejected"] += 1
        elif status in {"done", "fixed", "completed"}:
            feedback_counts["done"] += 1
        else:
            feedback_counts["open"] += 1

    # 3. Stale script aggregation
    stale_alerts = summary.get("stale_script_alerts", [])
    stale_script_list = []
    for alert in stale_alerts:
        stale_script_list.append({
            "file": alert.get("file", ""),
            "trigger": alert.get("trigger", ""),
            "reason": alert.get("reason", "") or alert.get("trigger", ""),
            "repo_id": alert.get("repo_id", "")
        })

    # 4. Failing and warning signals
    warnings = summary.get("warnings", [])
    failures = []
    
    # Extract recent failed outcomes
    for event in recent_events:
        if event.get("result") == "failed" or event.get("success") is False:
            failures.append({
                "timestamp": event.get("timestamp", ""),
                "tool": event.get("tool", ""),
                "error": event.get("error", "Unknown tool error"),
                "repo_id": event.get("repo_id", "") or active_repo_id
            })
            
    outcomes_dict = summary.get("outcomes", {})
    # Look through recent outcomes for failures
    recent_outcomes = summary.get("recent_outcomes", [])
    for out in recent_outcomes:
        if out.get("success") is False:
            failures.append({
                "timestamp": out.get("timestamp", ""),
                "tool": out.get("tool", "outcome"),
                "error": out.get("event", "Task failed/abandoned"),
                "repo_id": out.get("repo_id", "") or active_repo_id
            })

    # Get Pi-Lite HEAD SHA
    pi_lite_sha = "unknown"
    pi_lite_repo = registry.repos.get("pi_lite")
    if pi_lite_repo and pi_lite_repo.get("head_sha"):
        pi_lite_sha = pi_lite_repo["head_sha"]
    else:
        # Fallback to manual git resolution for pi_lite repo
        try:
            import subprocess
            pi_lite_sha = subprocess.check_output(
                ["git", "-C", PI_LITE_ROOT, "rev-parse", "--short", "HEAD"],
                stderr=subprocess.DEVNULL
            ).decode().strip()
        except Exception:
            pass

    # Compile the final JSON structure
    generated_at_dt = datetime.now(timezone.utc)
    generated_at_str = generated_at_dt.isoformat()

    repos_meta = []
    for r_id, r_info in registry.repos.items():
        repos_meta.append({
            "id": r_id,
            "path": str(r_info["path"]),
            "role": r_info["role"],
            "branch": r_info.get("branch", "unknown"),
            "head_sha": r_info.get("head_sha", "unknown"),
            "dirty": r_info.get("dirty", False)
        })

    digest_data = {
        "generated_at": generated_at_str,
        "project_name": registry.project_name,
        "repos": repos_meta,
        "active_repo": active_repo_id,
        "source_mode": "all",
        "pi_lite_sha": pi_lite_sha,
        "telemetry": {
            "total": total_telemetry,
            "live": live_count,
            "backfill": backfill_count
        },
        "feedback": feedback_counts,
        "stale_scripts": {
            "total": len(stale_script_list),
            "alerts": stale_script_list
        },
        "recent_failures_or_warnings": {
            "warnings": warnings,
            "failures": failures[:10]  # Limit to most recent 10 failures
        }
    }

    # Generate Markdown output
    md_lines = []
    md_lines.append(f"# Daily Health Digest - {registry.project_name}")
    md_lines.append(f"Generated at: `{generated_at_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}`  ")
    md_lines.append(f"Pi-Lite Engine Commit: `{pi_lite_sha}`\n")

    md_lines.append("## 📦 Project Configuration")
    md_lines.append(f"**Multi-Repo Mode**: `{'Yes' if registry.is_multi_repo else 'No'}`  ")
    md_lines.append(f"**Active Repository**: `{active_repo_id}`\n")

    md_lines.append("| Repository | Role | Git Branch | HEAD SHA | Status |")
    md_lines.append("| :--- | :--- | :--- | :--- | :--- |")
    for r in repos_meta:
        status_str = "🔴 Dirty" if r["dirty"] else "🟢 Clean"
        md_lines.append(f"| {r['id']} | {r['role']} | `{r['branch']}` | `{r['head_sha'][:7]}` | {status_str} |")
    md_lines.append("")

    md_lines.append("## 📊 Telemetry Statistics")
    md_lines.append(f"* **Total Telemetry Logs**: `{total_telemetry}`")
    md_lines.append(f"* **Live Ingestions**: `{live_count}`")
    md_lines.append(f"* **Backfilled Provences**: `{backfill_count}`\n")

    md_lines.append("## 🛠️ Feedback Triage Checklist Status")
    md_lines.append(f"* **Total Actions Tracked**: `{feedback_counts['total']}`")
    md_lines.append(f"  * 🔴 **Open/Active**: `{feedback_counts['open']}`")
    md_lines.append(f"  * 🟡 **In Progress**: `{feedback_counts['in_progress']}`")
    md_lines.append(f"  * ⚪ **Rejected/Deferred**: `{feedback_counts['rejected']}`")
    md_lines.append(f"  * 🟢 **Completed/Fixed**: `{feedback_counts['done']}`\n")

    md_lines.append("## 🔍 Stale Script Warning Scans")
    if not stale_script_list:
        md_lines.append("🟢 **No stale scripts or event-loop test conflicts detected!**\n")
    else:
        md_lines.append(f"⚠️ **{len(stale_script_list)} potential script drifts detected:**\n")
        md_lines.append("| Repository | Script Path | Warning Reason |")
        md_lines.append("| :--- | :--- | :--- |")
        for alert in stale_script_list:
            md_lines.append(f"| {alert['repo_id']} | `{alert['file']}` | {alert['reason']} |")
        md_lines.append("")

    md_lines.append("## ⚠️ Recent platform Failures & Warnings")
    if not warnings and not failures:
        md_lines.append("🟢 **All operational layers are running optimally with zero warnings.**\n")
    else:
        if warnings:
            md_lines.append("### Warnings Found:")
            for w in warnings:
                md_lines.append(f"* ⚠️ {w}")
            md_lines.append("")
        if failures:
            md_lines.append("### Failures Detected:")
            md_lines.append("| Timestamp | Tool/Source | Error/Message |")
            md_lines.append("| :--- | :--- | :--- |")
            for f in failures:
                md_lines.append(f"| {f['timestamp']} | `{f['tool']}` | {f['error']} |")
            md_lines.append("")

    md_content = "\n".join(md_lines)

    # Save outputs to .pi_lite/reports/
    reports_dir = repo_root / ".pi_lite" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    md_path = reports_dir / "daily_health_digest.md"
    json_path = reports_dir / "daily_health_digest.json"

    md_path.write_text(md_content, encoding="utf-8")
    json_path.write_text(json.dumps(digest_data, indent=2), encoding="utf-8")

    print(f"✅ Daily Health Digest written successfully!")
    print(f"   - Markdown: {md_path}")
    print(f"   - JSON:     {json_path}")

if __name__ == "__main__":
    run_daily_digest()
