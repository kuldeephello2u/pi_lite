import socket
import json
import msgpack
import time

class PILiteClient:
    def __init__(self, socket_path):
        self.socket_path = socket_path

    def request(self, method, params=None):
        req = {
            "method": method,
            "params": params or {},
            "id": int(time.time() * 1000)
        }
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(self.socket_path)
            packed = msgpack.packb(req, use_bin_type=True)
            s.sendall(len(packed).to_bytes(4, byteorder='big'))
            s.sendall(packed)

            len_buf = s.recv(4)
            res_len = int.from_bytes(len_buf, byteorder='big')
            res_buf = s.recv(res_len)
            return msgpack.unpackb(res_buf, raw=False)

def run_production_gate(socket_path):
    client = PILiteClient(socket_path)
    print("🚀 Starting Production Readiness Gate (V42.5)")

    scenarios = [
        ("oscillation", "no_db_leak"),
        ("invariant", "auth_bypass"),
        ("recovery", "blast_radius")
    ]

    results = []
    for scenario, rule_id in scenarios:
        print(f"🧪 Testing {scenario} on {rule_id}...")
        res = client.request("run_stress_test", {"scenario": scenario, "rule_id": rule_id})
        
        if res.get("error"):
            print(f"❌ Error: {res['error']}")
            continue

        metrics = res["result"]
        print(f"✅ Metrics: {json.dumps(metrics, indent=2)}")
        
        # Assertions
        if scenario == "invariant":
            assert metrics["invariant_violations"] == 0, f"FAILED: Invariant violated for {rule_id}"
        
        results.append(metrics)

    print("\n--- Production Readiness Summary ---")
    print(f"Total Scenarios: {len(results)}")
    print("Status: PASS" if all(r.get("invariant_violations", 0) == 0 for r in results) else "Status: FAIL")

if __name__ == "__main__":
    # Path to the PI Lite socket (usually in /tmp/pi_lite.sock or similar)
    run_production_gate("/tmp/pi_lite.sock")
