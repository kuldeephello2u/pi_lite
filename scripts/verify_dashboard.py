#!/usr/bin/env python3
import sys
import json
import urllib.request
import urllib.error
from pathlib import Path

# Colorized logging
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BOLD = "\033[1m"

def print_status(message: str, success: bool):
    prefix = f"{GREEN}✓" if success else f"{RED}✗"
    print(f"{prefix} {message}{RESET}")

def test_endpoint(url: str, is_json: bool = False) -> tuple[bool, str, any]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Pi-Lite-Verifier/1.0"})
        with urllib.request.urlopen(req, timeout=5) as response:
            status = response.status
            content = response.read().decode("utf-8")
            if status != 200:
                return False, f"HTTP Status {status}", None
            if is_json:
                try:
                    data = json.loads(content)
                    return True, "OK", data
                except json.JSONDecodeError as e:
                    return False, f"JSON Decode Error: {e}", None
            return True, "OK", content
    except urllib.error.URLError as e:
        return False, f"Connection Failed: {e}", None
    except Exception as e:
        return False, f"Unexpected Error: {e}", None

def main():
    print(f"{BOLD}=== Pi-Lite Dashboard Smoke Test & Verification ==={RESET}\n")

    port = os.environ.get("PI_LITE_DASHBOARD_PORT", "8766")
    base_url = f"http://localhost:{port}"
    print(f"Target Server: {base_url}\n")

    # 1. Verify Connectivity
    success, msg, _ = test_endpoint(f"{base_url}/")
    if not success:
        print(f"{RED}ERROR: Pi-Lite Dashboard is not running on {base_url}.{RESET}")
        print("Please start it first using:")
        print("   bash pi_lite_start.sh --root <project-root>")
        sys.exit(1)
    
    print_status("Connection to dashboard port established successfully.", True)

    # 2. Check Static Landing HTML Page
    success, msg, html = test_endpoint(f"{base_url}/")
    if success and "<title>Pi Lite Telemetry Dashboard</title>" in html:
        print_status("HTML static landing page loads and contains title 'Pi Lite Telemetry Dashboard'.", True)
    else:
        print_status(f"Static landing page verification failed: {msg}", False)
        sys.exit(1)

    # 3. Verify /api/summary Structure
    success, msg, summary = test_endpoint(f"{base_url}/api/summary", is_json=True)
    if success:
        print_status("API Endpoint '/api/summary' returns valid JSON.", True)
        
        # Verify required keys
        required_keys = ["project", "tool_usage", "agent_feedback", "stale_script_alerts"]
        missing = [k for k in required_keys if k not in summary]
        if not missing:
            print_status(f"All expected keys present: {required_keys}", True)
        else:
            print_status(f"Missing expected keys: {missing}", False)
            sys.exit(1)
    else:
        print_status(f"API '/api/summary' verification failed: {msg}", False)
        sys.exit(1)

    # 4. Verify /api/topology-readiness
    success, msg, readiness = test_endpoint(f"{base_url}/api/topology-readiness", is_json=True)
    if success:
        print_status("API Endpoint '/api/topology-readiness' returns valid JSON.", True)
        print(f"   Readiness State: {readiness.get('state')} (Ready: {readiness.get('ready')})")
        print(f"   Files Scanned:   {readiness.get('files_scanned')}")
    else:
        print_status(f"API '/api/topology-readiness' verification failed: {msg}", False)

    print(f"\n{GREEN}🎉 Automated backend API smoke verification PASSED!{RESET}\n")

    # Display Manual Checklist instructions
    print(f"{BOLD}=== Interactive Dashboard Verification Steps ==={RESET}")
    print("1. Open http://localhost:8765 in a browser tab.")
    print("2. Confirm the Project Context summary card is rendered on the top header.")
    print("3. Check that the Telemetry Filter select dropdown (id='telemetryFilter') exists.")
    print("4. Select 'Live Only' and verify estimated tags vanish from the telemetry logs.")
    print("5. Verify the Stale Script alerts panel shows relevant script analysis warnings.")
    print("6. Verify Agent Feedback lifecycle groups (Open, In Progress, Rejected, Done) render.")
    print("7. Verify 'Rejected' and 'Done' collapsible cards are collapsed by default.")
    print("\nUse the browser subagent tool to visually execute these steps.")

if __name__ == "__main__":
    main()
