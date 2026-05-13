#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from summary import build_summary

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        query_params = urllib.parse.parse_qs(parsed_url.query)
        root_param = query_params.get("root", [None])[0]

        if parsed_url.path == "/api/export":
            from export_bundle import create_bundle
            zip_path = create_bundle(root_path=root_param)
            
            with open(zip_path, "rb") as f:
                payload = f.read()
                
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{zip_path.name}"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if parsed_url.path.startswith("/api/summary"):
            payload = json.dumps(build_summary(root_path=root_param), indent=2, sort_keys=True).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if parsed_url.path == "/":
            self.path = "/index.html"

        return super().do_GET()

    def translate_path(self, path):
        # Strip query params for static file translation
        clean_path = urllib.parse.urlparse(path).path
        return str(STATIC / clean_path.lstrip("/"))


if __name__ == "__main__":
    host = os.environ.get("PI_LITE_DASHBOARD_HOST", "127.0.0.1")
    port = int(os.environ.get("PI_LITE_DASHBOARD_PORT", 8002))
    print(f"Pi Lite dashboard running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
