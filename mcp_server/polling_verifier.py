# Polling and Declarative Verification for Pi-Lite Outcomes

import time
import socket
import urllib.request
import urllib.parse
import base64
import hashlib
import re
import os
import logging
from typing import Dict, Any, List, Tuple

logger = logging.getLogger("pi_lite.polling_verifier")

class PollingVerifier:
    def __init__(self, path_translator=None):
        self.path_translator = path_translator

    def verify_tcp_port(self, host: str, port: int, timeout_sec: float) -> Tuple[bool, str]:
        """Verify if a TCP port is open."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout_sec)
            result = sock.connect_ex((host, port))
            sock.close()
            if result == 0:
                return True, "Passed"
            return False, f"Connection failed with errno {result}"
        except Exception as e:
            return False, f"Error: {e}"

    def verify_http_health(self, url: str, expected_status: int, timeout_sec: float) -> Tuple[bool, str]:
        """Verify if an HTTP endpoint returns the expected status code."""
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Pi-Lite Telemetry'})
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                status = resp.status
                if status == expected_status:
                    return True, "Passed"
                return False, f"Returned status {status}, expected {expected_status}"
        except urllib.error.HTTPError as e:
            if e.code == expected_status:
                return True, "Passed"
            return False, f"HTTP Error {e.code}: {e.reason}"
        except Exception as e:
            return False, f"Connection failed: {e}"

    def verify_websocket(self, url: str, message_contains: str | None, timeout_sec: float) -> Tuple[bool, str]:
        """Verify WebSocket connectivity and optionally scan the first message payload."""
        try:
            parsed = urllib.parse.urlparse(url)
            host = parsed.hostname
            if not host:
                return False, "Invalid WebSocket URL: no host"
            port = parsed.port or (443 if parsed.scheme == "wss" else 80)
            
            sock = socket.create_connection((host, port), timeout=timeout_sec)
            if parsed.scheme == "wss":
                import ssl
                context = ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=host)
                
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
                
            key = base64.b64encode(os.urandom(16)).decode('utf-8')
            handshake = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(handshake.encode('utf-8'))
            
            response = sock.recv(4096)
            if b"HTTP/1.1 101" not in response:
                sock.close()
                return False, "Handshake failed: 101 Switching Protocols not returned"
                
            if message_contains:
                # Read text frame (opcode 0x1)
                frame = sock.recv(4096)
                if len(frame) >= 2:
                    opcode = frame[0] & 0x0f
                    payload_len = frame[1] & 0x7f
                    if payload_len == 126:
                        header_len = 4
                        actual_len = int.from_bytes(frame[2:4], byteorder='big')
                    elif payload_len == 127:
                        header_len = 10
                        actual_len = int.from_bytes(frame[2:10], byteorder='big')
                    else:
                        header_len = 2
                        actual_len = payload_len
                        
                    payload = frame[header_len:header_len+actual_len]
                    msg = payload.decode('utf-8', errors='ignore')
                    sock.close()
                    if message_contains in msg:
                        return True, "Passed"
                    return False, f"Message did not contain pattern '{message_contains}' (received: {msg[:100]})"
                sock.close()
                return False, "No data frame received"
            sock.close()
            return True, "Passed"
        except Exception as e:
            return False, f"WebSocket failed: {e}"

    def verify_log_pattern(self, file_path: str, pattern: str) -> Tuple[bool, str]:
        """Check if a log file exists and contains the specified pattern."""
        # Safety translate path if translator exists
        if self.path_translator:
            file_path = self.path_translator.to_host(file_path)
            
        # Ensure path is normalized and not escaping root (if path_translator exists)
        if self.path_translator:
            from mcp_server.path_translator import is_subpath
            if not is_subpath(self.path_translator.workspace_root, file_path):
                return False, "Security constraint: log path escapes workspace root"

        if not os.path.exists(file_path):
            return False, f"Log file does not exist at {file_path}"
            
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            if re.search(pattern, content):
                return True, "Passed"
            return False, f"Pattern '{pattern}' not found in log file"
        except Exception as e:
            return False, f"Error reading log file: {e}"

    def run_polling_verification(self, polling_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Runs the list of declarative checks in a single, coordinated polling loop.
        Returns detailed per-condition results, elapsed times, and overall success.
        """
        timeout_ms = polling_config.get("timeout_ms", 5000)
        interval_ms = polling_config.get("interval_ms", 500)
        conditions = polling_config.get("conditions", [])
        
        timeout_sec = timeout_ms / 1000.0
        interval_sec = interval_ms / 1000.0
        
        start_time = time.perf_counter()
        results: List[Dict[str, Any]] = []
        
        # Initialize conditions as pending
        pending_conditions = []
        for idx, cond in enumerate(conditions):
            pending_conditions.append({
                "index": idx,
                "type": cond.get("type"),
                "config": cond,
                "passed": False,
                "error": "Pending execution",
                "elapsed_ms": 0.0
            })
            
        while (time.perf_counter() - start_time) < timeout_sec:
            all_passed = True
            
            for cond_state in pending_conditions:
                if cond_state["passed"]:
                    continue
                    
                cond_type = cond_state["type"]
                config = cond_state["config"]
                cond_start = time.perf_counter()
                
                passed = False
                error = ""
                
                try:
                    if cond_type == "tcp_port_open":
                        host = config.get("host", "127.0.0.1")
                        port = int(config.get("port", 0))
                        passed, error = self.verify_tcp_port(host, port, interval_sec)
                    elif cond_type == "http_health_ok":
                        url = config.get("url", "")
                        expected = int(config.get("expected_status", 200))
                        passed, error = self.verify_http_health(url, expected, interval_sec)
                    elif cond_type == "websocket_message_received":
                        url = config.get("url", "")
                        msg_contains = config.get("message_contains")
                        passed, error = self.verify_websocket(url, msg_contains, interval_sec)
                    elif cond_type == "log_pattern_observed":
                        f_path = config.get("file_path", "")
                        pat = config.get("pattern", "")
                        passed, error = self.verify_log_pattern(f_path, pat)
                    else:
                        passed, error = False, f"Unknown condition type: {cond_type}"
                except Exception as ex:
                    passed, error = False, f"Unhandled error: {ex}"
                    
                if passed:
                    cond_state["passed"] = True
                    cond_state["error"] = "Passed"
                    cond_state["elapsed_ms"] = round((time.perf_counter() - start_time) * 1000, 2)
                else:
                    all_passed = False
                    cond_state["error"] = error
                    
            if all_passed:
                break
                
            time.sleep(interval_sec)
            
        total_elapsed = round((time.perf_counter() - start_time) * 1000, 2)
        overall_success = True
        
        # Finalize results
        for cond_state in pending_conditions:
            if not cond_state["passed"]:
                overall_success = False
                if cond_state["error"] == "Pending execution":
                    cond_state["error"] = "Timeout reached before evaluation"
                else:
                    cond_state["error"] = f"Timeout reached: {cond_state['error']}"
                    
            results.append({
                "type": cond_state["type"],
                "status": "passed" if cond_state["passed"] else "failed",
                "elapsed_ms": cond_state["elapsed_ms"] if cond_state["passed"] else total_elapsed,
                "error": cond_state["error"] if not cond_state["passed"] else None
            })
            
        return {
            "success": overall_success,
            "elapsed_ms": total_elapsed,
            "conditions": results
        }
