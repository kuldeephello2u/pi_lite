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
from dashboard.summary import build_summary, get_active_repo_root
from mcp_server.open_api_checker import compare_openapi_schemas, get_generated_openapi

def run_weekly_digest():
    env_root = os.environ.get("PI_LITE_ROOT")
    repo_root = Path(env_root) if env_root else get_active_repo_root()
    registry = ProjectRegistry(repo_root)
    active_repo_id = os.environ.get("PI_LITE_ACTIVE_REPO") or repo_root.name

    # Build the core summary using range_name="all_time" to cover all logs
    summary = build_summary(range_name="all_time")

    # 1. Topology analysis
    topology = summary.get("topology", {})
    services = topology.get("services", [])
    http_routes = topology.get("http_routes", [])
    proto_rpcs = topology.get("proto_rpcs", [])
    topics = topology.get("topics", [])
    websocket_messages = topology.get("websocket_messages", [])
    files_scanned = topology.get("files_scanned", 0)

    # 2. OpenAPI Drift Detection across repositories
    openapi_drifts = {}
    for r_id, r_info in registry.repos.items():
        r_path = Path(r_info["path"])
        openapi_file = r_path / "backend" / "openapi.json"
        if openapi_file.exists():
            try:
                with open(openapi_file, encoding="utf-8") as f:
                    committed_schema = json.load(f)
                generated_schema = get_generated_openapi(str(r_path))
                added, removed, changed = compare_openapi_schemas(committed_schema, generated_schema)
                openapi_drifts[r_id] = {
                    "has_openapi": True,
                    "drift_detected": bool(added or removed or changed),
                    "added": added,
                    "removed": removed,
                    "changed": changed,
                    "error": None
                }
            except Exception as e:
                openapi_drifts[r_id] = {
                    "has_openapi": True,
                    "drift_detected": False,
                    "added": [],
                    "removed": [],
                    "changed": [],
                    "error": str(e)
                }
        else:
            openapi_drifts[r_id] = {
                "has_openapi": False,
                "drift_detected": False,
                "added": [],
                "removed": [],
                "changed": [],
                "error": None
            }

    # 3. Trends Snapshot (Current weekly baseline)
    stale_alerts = summary.get("stale_script_alerts", [])
    feedback = summary.get("agent_feedback", {})
    all_feedback_entries = feedback.get("all_entries", [])
    
    open_feedback_count = sum(1 for fb in all_feedback_entries if fb.get("status", "open").lower().strip() in {"open", "active"})
    in_progress_feedback_count = sum(1 for fb in all_feedback_entries if fb.get("status", "").lower().strip() in {"in_progress", "in progress", "started"})

    # Get Pi-Lite HEAD SHA
    pi_lite_sha = "unknown"
    pi_lite_repo = registry.repos.get("pi_lite")
    if pi_lite_repo and pi_lite_repo.get("head_sha"):
        pi_lite_sha = pi_lite_repo["head_sha"]
    else:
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

    # Prepare safe service list for JSON representation
    safe_services = []
    for s in services:
        if isinstance(s, dict):
            safe_services.append(s)
        else:
            safe_services.append({
                "name": str(s),
                "type": "unknown",
                "file": "unknown"
            })

    digest_data = {
        "generated_at": generated_at_str,
        "project_name": registry.project_name,
        "repos": repos_meta,
        "active_repo": active_repo_id,
        "source_mode": "all",
        "pi_lite_sha": pi_lite_sha,
        "topology": {
            "files_scanned": files_scanned,
            "counts": {
                "services": len(services),
                "http_routes": len(http_routes),
                "proto_rpcs": len(proto_rpcs),
                "topics": len(topics),
                "websocket_messages": len(websocket_messages)
            },
            "services": safe_services
        },
        "openapi_drift": openapi_drifts,
        "stale_scripts_trend": {
            "current_count": len(stale_alerts),
            "alerts": [{"file": a.get("file", ""), "trigger": a.get("trigger", ""), "repo_id": a.get("repo_id", "")} for a in stale_alerts]
        },
        "feedback_trend": {
            "total_count": len(all_feedback_entries),
            "open_count": open_feedback_count,
            "in_progress_count": in_progress_feedback_count
        }
    }

    # Generate Markdown output
    md_lines = []
    md_lines.append(f"# Weekly Architecture & Drift Digest - {registry.project_name}")
    md_lines.append(f"Generated at: `{generated_at_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}`  ")
    md_lines.append(f"Pi-Lite Engine Commit: `{pi_lite_sha}`\n")

    md_lines.append("## 📦 Project Repositories Status")
    md_lines.append(f"**Multi-Repo Mode**: `{'Yes' if registry.is_multi_repo else 'No'}`  ")
    md_lines.append(f"**Active Repository**: `{active_repo_id}`\n")

    md_lines.append("| Repository | Role | Git Branch | HEAD SHA | Status |")
    md_lines.append("| :--- | :--- | :--- | :--- | :--- |")
    for r in repos_meta:
        status_str = "🔴 Dirty" if r["dirty"] else "🟢 Clean"
        md_lines.append(f"| {r['id']} | {r['role']} | `{r['branch']}` | `{r['head_sha'][:7]}` | {status_str} |")
    md_lines.append("")

    md_lines.append("## 🌐 Service Topology Summary")
    md_lines.append(f"* **Files Scanned**: `{files_scanned}`")
    md_lines.append(f"* **Microservices Discovered**: `{len(services)}`")
    md_lines.append(f"* **HTTP Route Handlers**: `{len(http_routes)}`")
    md_lines.append(f"* **Protobuf RPC Calls**: `{len(proto_rpcs)}`")
    md_lines.append(f"* **Message Broker Topics/ZMQ**: `{len(topics)}`")
    md_lines.append(f"* **WebSocket Subscriptions**: `{len(websocket_messages)}`\n")

    md_lines.append("### Service Boundaries Mapping")
    if not services:
        md_lines.append("*No service boundaries detected yet.*\n")
    else:
        for s in safe_services:
            md_lines.append(f"* 🏢 **{s['name']}** ({s['type']}) — defined in `{s['file']}`")
        md_lines.append("")

    md_lines.append("## 🔌 OpenAPI Schema Drift Status")
    has_any_openapi = any(status["has_openapi"] for status in openapi_drifts.values())
    if not has_any_openapi:
        md_lines.append("⚪ **No `backend/openapi.json` files found in repositories. Skipping schema checks.**\n")
    else:
        for r_id, status in openapi_drifts.items():
            md_lines.append(f"### Repository: `{r_id}`")
            if not status["has_openapi"]:
                md_lines.append("No OpenAPI contract defined for this repository.\n")
                continue
                
            if status["error"]:
                md_lines.append(f"⚠️ **Error parsing API schemas**: `{status['error']}`\n")
                continue
                
            if not status["drift_detected"]:
                md_lines.append("🟢 **Committed and generated OpenAPI contracts are in absolute sync.**\n")
            else:
                md_lines.append("🔴 **Schema Drift Detected!** The following API boundaries have drifted:\n")
                if status["added"]:
                    md_lines.append("**Added Routes:**")
                    for route in status["added"]:
                        md_lines.append(f"* `[+]` `{route}`")
                    md_lines.append("")
                if status["removed"]:
                    md_lines.append("**Removed Routes:**")
                    for route in status["removed"]:
                        md_lines.append(f"* `[-]` `{route}`")
                    md_lines.append("")
                if status["changed"]:
                    md_lines.append("**Modified Schema Details:**")
                    for route in status["changed"]:
                        md_lines.append(f"* `[~]` `{route}`")
                    md_lines.append("")

    md_lines.append("## 📈 Platform Invariant Trends")
    md_lines.append(f"* **Stale Script Warning Snapshot**: `{len(stale_alerts)}` active warnings")
    md_lines.append(f"* **Feedback Backlog Snapshot**: `{len(all_feedback_entries)}` total items (`{open_feedback_count}` open, `{in_progress_feedback_count}` in progress)\n")

    md_content = "\n".join(md_lines)

    # Save outputs to .pi_lite/reports/
    reports_dir = repo_root / ".pi_lite" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    md_path = reports_dir / "weekly_architecture_digest.md"
    json_path = reports_dir / "weekly_architecture_digest.json"

    md_path.write_text(md_content, encoding="utf-8")
    json_path.write_text(json.dumps(digest_data, indent=2), encoding="utf-8")

    print(f"✅ Weekly Architecture Digest written successfully!")
    print(f"   - Markdown: {md_path}")
    print(f"   - JSON:     {json_path}")

if __name__ == "__main__":
    run_weekly_digest()
