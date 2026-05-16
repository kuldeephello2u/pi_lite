#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from summary import build_file_facts, build_summary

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
    has_topology_object = isinstance(status.get("topology"), dict)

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
    return summary


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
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

            if parsed.path == "/api/summary":
                summary = build_summary(include_file_facts=query_flag(params, "include_file_facts"))
                send_json(self, enrich_summary(summary))
                return

            if parsed.path == "/api/topology-readiness":
                summary = build_summary(include_file_facts=False)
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

            if parsed.path == "/":
                self.path = "/index.html"

            return super().do_GET()
        except Exception as e:
            print(f"[DASHBOARD ERROR] {e}")
            send_json(self, {"error": str(e)}, status=500)

    def do_POST(self):
        try:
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
    host = "127.0.0.1"
    port = 8765
    print(f"Pi Lite dashboard running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
