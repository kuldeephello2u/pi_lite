#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from functools import lru_cache
from summary import build_file_facts, build_summary, load_agent_feedback, load_all_agent_feedback, get_active_repo_root, build_topology_summary

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATIC = HERE / "static"


def send_json(handler, payload_obj, status=200):
    payload = json.dumps(payload_obj, indent=2, sort_keys=True).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def query_flag(params, name: str) -> bool:
    value = params.get(name, ["false"])[0]
    return str(value).lower() in {"1", "true", "yes", "on"}


def topology_readiness(summary: dict) -> dict:
    """Return explicit readiness metadata so zero files is not mistaken for a failed scan."""
    topology = summary.get("topology") if isinstance(summary, dict) else {}
    topology = topology if isinstance(topology, dict) else {}
    reports = summary.get("reports") if isinstance(summary, dict) else {}
    reports = reports if isinstance(reports, dict) else {}
    status = reports.get("status") if isinstance(reports.get("status"), dict) else {}

    files_scanned = int(topology.get("files_scanned") or 0)
    route_count = len(topology.get("http_routes") or [])
    client_call_count = len(topology.get("client_calls") or [])
    file_facts_count = int(topology.get("file_facts_count") or 0)
    has_status_report = bool(status.get("_path"))
    status_error = status.get("error")
    has_topology_object = isinstance(status.get("topology"), dict) or isinstance(status.get("topology_summary"), dict)

    if status_error:
        state = "error"
        ready = False
        message = f"Topology status report could not be read: {status_error}"
        action = "Inspect .pi_lite/reports/latest_status.json and restart Pi Lite if needed."
    elif not has_status_report:
        state = "not_scanned"
        ready = False
        message = "Topology has not been scanned yet."
        action = "Run scan_topology once through the MCP bridge, then refresh the dashboard."
    elif not has_topology_object:
        state = "not_scanned"
        ready = False
        message = "Status report exists, but it does not include topology data yet."
        action = "Run scan_topology once through the MCP bridge, then refresh the dashboard."
    elif files_scanned <= 0:
        state = "empty"
        ready = False
        message = "Topology report is present but contains zero scanned files."
        action = "Confirm the target --root is correct, then run scan_topology again."
    else:
        state = "ready"
        ready = True
        message = f"Topology ready: {files_scanned} files scanned."
        action = None

    return {
        "ready": ready,
        "state": state,
        "message": message,
        "action": action,
        "files_scanned": files_scanned,
        "file_facts_count": file_facts_count,
        "http_routes": route_count,
        "client_calls": client_call_count,
        "status_report": status.get("_path"),
    }


def task_telemetry_readiness(summary: dict) -> dict:
    """Explain whether task metrics are exact or inferred from tool/session telemetry."""
    provenance = summary.get("provenance") if isinstance(summary, dict) else {}
    provenance = provenance if isinstance(provenance, dict) else {}
    recent = summary.get("recent") if isinstance(summary.get("recent"), list) else []
    outcomes = summary.get("outcomes") if isinstance(summary.get("outcomes"), dict) else {}

    tool_rows = int(provenance.get("tool_log_rows") or len(recent) or 0)
    outcome_rows = int(provenance.get("outcome_rows") or outcomes.get("total") or 0)
    sessions = sorted({
        str((row.get("context") or {}).get("session_id"))
        for row in recent
        if isinstance(row, dict) and (row.get("context") or {}).get("session_id")
    })
    task_ids = sorted({
        str(row.get("task_id"))
        for row in recent
        if isinstance(row, dict) and row.get("task_id")
    })

    if task_ids:
        state = "exact"
        message = f"Exact task telemetry available for {len(task_ids)} task IDs."
        action = None
    elif tool_rows and not outcome_rows:
        state = "tool_only"
        message = "Tool usage exists, but no task/outcome telemetry has been recorded."
        action = "Call task_started plus edit_completed/tests_run/commit_created/task_abandoned during agent workflows."
    elif tool_rows:
        state = "session_inferred"
        message = "Tool usage exists without task IDs; dashboard can only infer sessions, not real tasks."
        action = "Add task_id to MCP tool telemetry or call task_started at task boundaries."
    else:
        state = "missing"
        message = "No agent task or tool telemetry found."
        action = "Confirm MCP tool logging is enabled and the dashboard PI_LITE_ROOT points at the target repo."

    return {
        "state": state,
        "exact": state == "exact",
        "tool_rows": tool_rows,
        "outcome_rows": outcome_rows,
        "task_ids": len(task_ids),
        "sessions": len(sessions),
        "message": message,
        "action": action,
        "display_mode": "exact_tasks" if state == "exact" else "inferred_sessions" if tool_rows else "missing",
    }


def status_probe_noise(summary: dict) -> dict:
    """Classify status startup/offline probes separately from real tool health failures."""
    tool_usage = summary.get("tool_usage") if isinstance(summary, dict) else {}
    tools = tool_usage.get("tools") if isinstance(tool_usage, dict) else []
    recent = summary.get("recent") if isinstance(summary.get("recent"), list) else []
    readiness = topology_readiness(summary)

    status_tool = None
    for tool in tools:
        if isinstance(tool, dict) and tool.get("tool") == "status":
            status_tool = tool
            break

    if not status_tool:
        return {"classified": False, "state": "absent", "message": "No status telemetry present."}

    calls = int(status_tool.get("calls") or 0)
    failures = int(status_tool.get("failures") or 0)
    retry_rate = float(status_tool.get("retry_rate") or 0)
    failure_rate = float(status_tool.get("failure_rate") or 0)
    status_rows = [r for r in recent if isinstance(r, dict) and (r.get("tool") or r.get("name")) == "status"]
    failed_status_rows = [r for r in status_rows if r.get("success") is False or r.get("error")]

    if not failures and retry_rate < 0.25:
        state = "healthy"
        message = "Status probes are healthy."
        action = None
        signal = None
    elif readiness["ready"]:
        state = "startup_or_stale_probe_noise"
        message = "Status probe failures/retries were observed, but current topology status is ready."
        action = "Treat this as startup/handshake telemetry noise unless new status failures continue after readiness."
        signal = "startup probe noise; current status ready"
    else:
        state = "status_probe_not_ready"
        message = "Status probes failed while topology is not ready."
        action = "Check substrate startup, socket readiness, and bridge logs."
        signal = "status probe failures while not ready"

    if signal:
        status_tool["effectiveness_signal"] = signal
        status_tool["status_probe_state"] = state
        status_tool["status_probe_failures"] = failures
        status_tool["status_probe_failed_recent"] = len(failed_status_rows)
        status_tool["status_probe_note"] = message

    return {
        "classified": bool(signal),
        "state": state,
        "message": message,
        "action": action,
        "calls": calls,
        "failures": failures,
        "failure_rate": failure_rate,
        "retry_rate": retry_rate,
        "recent_failures": len(failed_status_rows),
        "current_topology_ready": readiness["ready"],
    }


def soften_status_warnings(summary: dict, probe: dict) -> None:
    if not probe.get("classified"):
        return
    warnings = summary.setdefault("warnings", [])
    filtered = []
    for warning in warnings:
        text = str(warning)
        if text.startswith("status: needs attention"):
            continue
        filtered.append(warning)
    replacement = f"Status telemetry classified: {probe['message']}"
    if probe.get("action"):
        replacement = f"{replacement} {probe['action']}"
    filtered.append(replacement)
    summary["warnings"] = filtered


def enrich_status_probe_noise(summary: dict) -> dict:
    probe = status_probe_noise(summary)
    summary["status_probe_noise"] = probe
    soften_status_warnings(summary, probe)
    return summary


def enrich_task_telemetry(summary: dict) -> dict:
    readiness = task_telemetry_readiness(summary)
    summary["task_telemetry_ready"] = readiness["exact"]
    summary["task_telemetry_state"] = readiness["state"]
    summary["task_telemetry_readiness"] = readiness

    antigravity = summary.setdefault("antigravity", {})
    antigravity["telemetry_state"] = readiness["state"]
    antigravity["telemetry_message"] = readiness["message"]
    antigravity["telemetry_action"] = readiness["action"]
    antigravity["tool_calls_observed"] = readiness["tool_rows"]
    antigravity["outcomes_observed"] = readiness["outcome_rows"]
    antigravity["sessions_observed"] = readiness["sessions"]

    if readiness["state"] != "exact" and readiness["tool_rows"] > 0:
        # Do not pretend these are real tasks. Keep exact task fields as-is and add explicit inferred counters.
        antigravity["inferred_activity_units"] = max(1, readiness["sessions"])
        antigravity["avg_calls_per_session"] = round(readiness["tool_rows"] / max(1, readiness["sessions"]), 2)
        warnings = summary.setdefault("warnings", [])
        warning = f"Task telemetry incomplete: {readiness['message']}"
        if readiness.get("action"):
            warning = f"{warning} {readiness['action']}"
        if warning not in warnings:
            warnings.append(warning)
    return summary


def enrich_summary(summary: dict) -> dict:
    readiness = topology_readiness(summary)
    summary["topology_ready"] = readiness["ready"]
    summary["topology_state"] = readiness["state"]
    summary["topology_readiness"] = readiness
    if not readiness["ready"]:
        warnings = summary.setdefault("warnings", [])
        warning = f"Topology readiness: {readiness['message']}"
        if readiness.get("action"):
            warning = f"{warning} {readiness['action']}"
        if warning not in warnings:
            warnings.append(warning)
    summary = enrich_status_probe_noise(summary)
    return enrich_task_telemetry(summary)


@lru_cache(maxsize=16)
def get_cached_summary(r, s, t):
    return build_summary(
        include_file_facts=False,
        range_name=r,
        source_filter=s,
        telemetry_filter=t
    )

class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            if parsed.path == "/api/keys":
                keys_file = Path(ROOT) / ".pi_lite" / "keys.json"
                data = {}
                if keys_file.exists():
                    try:
                        with open(keys_file, "r") as f:
                            raw = json.load(f)
                            for k, v in raw.items():
                                if v:
                                    data[k] = v[:6] + "..." if len(v) > 6 else "***"
                                else:
                                    data[k] = ""
                    except Exception:
                        pass
                send_json(self, {"GROQ_API_KEY": data.get("GROQ_API_KEY", ""), "GEMINI_API_KEY": data.get("GEMINI_API_KEY", "")})
                return

            if parsed.path == "/api/export":
                from export_bundle import create_bundle
                zip_path = create_bundle()
                with open(zip_path, "rb") as f:
                    payload = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{zip_path.name}"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed.path == "/api/agent-feedback":
                send_json(self, load_all_agent_feedback(get_active_repo_root()))
                return

            if parsed.path == "/api/summary":
                range_param = params.get("range", ["current_session"])[0]
                source_param = params.get("source", ["all"])[0]
                telemetry_filter_param = params.get("telemetry_filter", ["all"])[0]
                summary = get_cached_summary(range_param, source_param, telemetry_filter_param)
                
                # We need a deep copy so enrich_summary doesn't mutate the cached version!
                import copy
                summary_copy = copy.deepcopy(summary)
                
                if query_flag(params, "include_file_facts"):
                    # This is heavy so we don't do it unless asked
                    pass # Not supported in cached path right now

                send_json(self, enrich_summary(summary_copy))
                return

            if parsed.path == "/api/benchmark-report":
                runs_dir = Path(os.environ.get("PI_LITE_ROOT", os.getcwd())) / ".pi_lite" / "reports" / "benchmark_runs"
                runs = []
                if runs_dir.exists():
                    for p in sorted(runs_dir.glob("*.json"), key=lambda x: x.stat().st_mtime):
                        try:
                            runs.append(json.loads(p.read_text(encoding="utf-8")))
                        except Exception:
                            pass
                send_json(self, {"runs": runs})
                return

            if parsed.path == "/api/topology-summary":
                send_json(self, build_topology_summary())
                return

            if parsed.path == "/api/topology-readiness":
                # Fast path: load only reports and topology, bypass loading telemetry logs
                from summary import REPORTS, first_json, prune_reports_payload, topology_from_reports
                raw_reports = {name: first_json(paths) for name, paths in REPORTS.items()}
                reports = prune_reports_payload(raw_reports, include_file_facts=False)
                topology = topology_from_reports(raw_reports, include_file_facts=False)
                summary = {
                    "reports": reports,
                    "topology": topology,
                }
                send_json(self, topology_readiness(summary))
                return

            if parsed.path == "/api/file-facts":
                service = params.get("service", [None])[0]
                path_filter = params.get("path", [None])[0]
                payload = build_file_facts(service=service, file=path_filter)
                summary = build_summary(include_file_facts=False)
                payload["topology_readiness"] = topology_readiness(summary)
                send_json(self, payload)
                return

            if parsed.path == "/api/diagnostics":
                active_repo = get_active_repo_root()
                data_dir = ROOT / ".pi_lite"
                reports_dir = data_dir / "reports"
                logs_dir = data_dir / "logs"
                current_log = logs_dir / "current" / "mcp_bridge.log"
                socket_path = "/tmp/pi_lite_xray.sock"
                
                send_json(self, {
                    "workspace_root": str(active_repo),
                    "pi_lite_root": str(ROOT),
                    "data_dir": str(data_dir),
                    "reports_dir": str(reports_dir),
                    "logs_dir": str(logs_dir),
                    "current_bridge_log": str(current_log),
                    "substrate_socket": socket_path,
                    "dashboard_port": self.server.server_address[1]
                })
                return

            if parsed.path == "/":
                self.path = "/index.html"

            return super().do_GET()
        except Exception as e:
            print(f"[DASHBOARD ERROR] {e}")
            send_json(self, {"error": str(e)}, status=500)

    def do_POST(self):
        try:
            if self.path == "/api/keys":
                content_length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(content_length).decode("utf-8")
                try:
                    payload = json.loads(body)
                except Exception as e:
                    send_json(self, {"ok": False, "error": f"Invalid JSON: {e}"}, status=400)
                    return
                
                groq_key = payload.get("GROQ_API_KEY", "").strip()
                gemini_key = payload.get("GEMINI_API_KEY", "").strip()
                
                keys_dir = Path(ROOT) / ".pi_lite"
                keys_dir.mkdir(parents=True, exist_ok=True)
                keys_file = keys_dir / "keys.json"
                
                existing = {}
                if keys_file.exists():
                    try:
                        with open(keys_file, "r") as f:
                            existing = json.load(f)
                    except Exception:
                        pass
                
                if groq_key and not groq_key.endswith("..."):
                    existing["GROQ_API_KEY"] = groq_key
                elif not groq_key and "GROQ_API_KEY" in existing:
                    existing.pop("GROQ_API_KEY")
                    
                if gemini_key and not gemini_key.endswith("..."):
                    existing["GEMINI_API_KEY"] = gemini_key
                elif not gemini_key and "GEMINI_API_KEY" in existing:
                    existing.pop("GEMINI_API_KEY")
                
                try:
                    with open(keys_file, "w") as f:
                        json.dump(existing, f, indent=2)
                except Exception as e:
                    send_json(self, {"ok": False, "error": f"Failed to write keys: {e}"}, status=500)
                    return
                
                if "GROQ_API_KEY" in existing:
                    os.environ["GROQ_API_KEY"] = existing["GROQ_API_KEY"]
                else:
                    os.environ.pop("GROQ_API_KEY", None)
                    
                if "GEMINI_API_KEY" in existing:
                    os.environ["GEMINI_API_KEY"] = existing["GEMINI_API_KEY"]
                else:
                    os.environ.pop("GEMINI_API_KEY", None)
                
                send_json(self, {"ok": True, "message": "Keys saved successfully"})
                return

            if self.path == "/api/reboot":
                project_root = os.environ.get("PI_LITE_ROOT", os.getcwd())
                script = ROOT / "scripts" / "reboot_bridge.sh"
                if not script.exists():
                    send_json(self, {"ok": False, "error": f"Missing reboot script: {script}"}, status=500)
                    return
                subprocess.Popen([str(script), "--root", project_root], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                send_json(self, {"ok": True, "message": "Bridge reboot requested", "root": project_root}, status=202)
                return

            self.send_response(404)
            self.end_headers()
        except Exception as e:
            print(f"[DASHBOARD ERROR] {e}")
            send_json(self, {"error": str(e)}, status=500)

    def translate_path(self, path):
        return str(STATIC / path.lstrip("/"))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Pi Lite Telemetry Dashboard Server")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PI_LITE_DASHBOARD_PORT") or os.environ.get("PORT") or 8766), help="Port to bind (default: 8766)")
    parser.add_argument("--host", type=str, default=os.environ.get("PI_LITE_DASHBOARD_HOST", "127.0.0.1"), help="Host interface (default: 127.0.0.1)")
    args = parser.parse_args()

    host = args.host
    port = args.port
    print(f"Pi Lite dashboard running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
