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
                send_json(self, build_summary(include_file_facts=query_flag(params, "include_file_facts")))
                return

            if parsed.path == "/api/file-facts":
                service = params.get("service", [None])[0]
                path_filter = params.get("path", [None])[0]
                send_json(self, build_file_facts(service=service, file=path_filter))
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
