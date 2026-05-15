#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from summary import build_summary

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATIC = HERE / "static"


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        try:
            if self.path == "/api/export":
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

            if self.path.startswith("/api/summary"):
                summary = build_summary()
                payload = json.dumps(summary, indent=2, sort_keys=True).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if self.path == "/":
                self.path = "/index.html"

            return super().do_GET()
        except Exception as e:
            print(f"[DASHBOARD ERROR] {e}")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            err_msg = json.dumps({"error": str(e)}).encode("utf-8")
            self.send_header("Content-Length", str(len(err_msg)))
            self.end_headers()
            self.wfile.write(err_msg)

    def do_POST(self):
        try:
            if self.path == "/api/reboot":
                project_root = os.environ.get("PI_LITE_ROOT", os.getcwd())
                script = ROOT / "scripts" / "reboot_bridge.sh"
                if not script.exists():
                    payload = json.dumps({"ok": False, "error": f"Missing reboot script: {script}"}).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                subprocess.Popen([str(script), "--root", project_root], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                payload = json.dumps({"ok": True, "message": "Bridge reboot requested", "root": project_root}).encode("utf-8")
                self.send_response(202)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()
        except Exception as e:
            print(f"[DASHBOARD ERROR] {e}")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            err_msg = json.dumps({"error": str(e)}).encode("utf-8")
            self.send_header("Content-Length", str(len(err_msg)))
            self.end_headers()
            self.wfile.write(err_msg)

    def translate_path(self, path):
        return str(STATIC / path.lstrip("/"))


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8765
    print(f"Pi Lite dashboard running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
