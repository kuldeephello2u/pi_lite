import http.server
import socketserver
import json
import os
from summary import DashboardSummary

PORT = 8765
DIRECTORY = os.path.join(os.path.dirname(__file__), "static")

class DashboardHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def do_GET(self):
        if self.path == "/api/summary":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            
            summary = DashboardSummary()
            self.wfile.write(json.dumps(summary.get_summary()).encode())
        else:
            return super().do_GET()

def run_server():
    print(f"🚀 Starting Pi Lite Observability Dashboard on http://127.0.0.1:{PORT}")
    with socketserver.TCPServer(("", PORT), DashboardHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n🛑 Dashboard server stopped.")
            httpd.shutdown()

if __name__ == "__main__":
    run_server()
