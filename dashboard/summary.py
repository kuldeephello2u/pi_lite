import json
import os
import time
from datetime import datetime

class DashboardSummary:
    def __init__(self, data_dir=".pi_lite"):
        self.data_dir = data_dir
        self.logs_dir = os.path.join(data_dir, "logs")
        self.reports_dir = os.path.join(data_dir, "reports")
        
    def get_latest_json(self, filename):
        path = os.path.join(self.reports_dir, filename)
        if os.path.exists(path):
            with open(path, "r") as f:
                return json.load(f)
        return {}

    def parse_mcp_logs(self):
        log_files = [
            os.path.join(self.logs_dir, "current", "mcp_tools.jsonl"),
            os.path.join(self.logs_dir, "mcp_tools.jsonl")
        ]
        
        calls = []
        for log_file in log_files:
            if os.path.exists(log_file):
                with open(log_file, "r") as f:
                    for line in f:
                        try:
                            calls.append(json.loads(line))
                        except:
                            continue
        return calls

    def calculate_effectiveness(self, calls):
        if not calls:
            return {}
            
        tools = {}
        for call in calls:
            t = call.get("tool", "unknown")
            if t not in tools:
                tools[t] = {"calls": 0, "failures": 0, "latencies": [], "abandoned": 0, "retries": 0, "edit_followups": 0}
            
            tools[t]["calls"] += 1
            if not call.get("success", True):
                tools[t]["failures"] += 1
            
            tools[t]["latencies"].append(call.get("latency_ms", 0))
            
            if call.get("abandoned", False):
                tools[t]["abandoned"] += 1
                
            # Heuristic for retries: same tool within 5 seconds of a failure/abandon
            # (In a real implementation we might use a trace_id)
            
            if call.get("followed_by_edit", False):
                tools[t]["edit_followups"] += 1

        summary = {}
        for t, data in tools.items():
            count = data["calls"]
            avg_lat = sum(data["latencies"]) / count if count > 0 else 0
            fail_rate = (data["failures"] / count) * 100 if count > 0 else 0
            abandon_rate = (data["abandoned"] / count) * 100 if count > 0 else 0
            
            warnings = []
            if avg_lat > 250: warnings.append("LATENCY_HIGH")
            if fail_rate > 10: warnings.append("FAILURE_RATE_HIGH")
            if abandon_rate > 25: warnings.append("ABANDON_RATE_HIGH")
            
            summary[t] = {
                "calls": count,
                "avg_latency_ms": round(avg_lat, 2),
                "failure_rate": round(fail_rate, 2),
                "abandon_rate": round(abandon_rate, 2),
                "edit_followup_count": data["edit_followups"],
                "warnings": warnings,
                "usefulness_signal": "GREEN" if not warnings else "YELLOW" if len(warnings) < 2 else "RED"
            }
        return summary

    def get_summary(self):
        status = self.get_latest_json("latest_status.json")
        telemetry = status.get("telemetry", {}) # Or direct if flattened
        
        mcp_calls = self.parse_mcp_logs()
        effectiveness = self.calculate_effectiveness(mcp_calls)
        
        # Fallback to telemetry if status is empty (e.g. from get_operational_stats)
        if not status:
            status = self.get_latest_json("verification_report.json")
            
        return {
            "system": {
                "nodes": status.get("graph_nodes", status.get("node_count", 0)),
                "edges": status.get("graph_edges", status.get("edge_count", 0)),
                "rss_mb": status.get("rss_mb", 0),
                "snapshot_size_kb": status.get("snapshot_size_kb", 0),
                "uptime_seconds": status.get("uptime_seconds", 0)
            },
            "cache": status.get("impact_cache", {}),
            "invalidation": status.get("watcher", {}),
            "security": status.get("security", {}),
            "tools": effectiveness,
            "timestamp": datetime.now().isoformat()
        }

if __name__ == "__main__":
    summary = DashboardSummary()
    print(json.dumps(summary.get_summary(), indent=2))
