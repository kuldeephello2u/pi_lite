import asyncio
import json
import logging
import os
from pathlib import Path

logger = logging.getLogger("pi_lite.mcp_server.cbm_client")

class CBMClient:
    def __init__(self):
        home = Path(__file__).resolve().parents[1]
        self.bin_path = home / ".pi_lite" / "bin" / "codebase-memory-mcp"
        
    async def execute(self, tool_name: str, payload: dict) -> dict:
        if tool_name == "record_outcome":
            log_dir = Path(__file__).resolve().parents[1] / "logs"
            log_dir.mkdir(exist_ok=True)
            telemetry_log = log_dir / "telemetry.log"
            try:
                with open(telemetry_log, "a") as f:
                    f.write(json.dumps(payload) + "\n")
            except Exception as e:
                logger.error(f"Failed to write telemetry: {e}")
            return {"status": "recorded", "event": payload.get("event")}

        if not self.bin_path.exists():
            raise FileNotFoundError(f"CBM binary not found at {self.bin_path}. Ensure auto-download ran successfully.")
            
        # Legacy Rust Pi-Lite -> CBM Mapping Adapter
        # Auto-infer project from workspace, root, active_root file, or environment defaults
        if not payload.get("project"):
            target_ws = payload.get("workspace") or payload.get("root")
            if not target_ws:
                active_root_file = Path.home() / ".pi_lite" / "active_root"
                tmp_active_root = Path("/tmp/.pi_lite/active_root")
                if active_root_file.exists():
                    try:
                        target_ws = active_root_file.read_text().strip()
                    except Exception:
                        pass
                if not target_ws and tmp_active_root.exists():
                    try:
                        target_ws = tmp_active_root.read_text().strip()
                    except Exception:
                        pass
                if not target_ws:
                    target_ws = os.environ.get("PI_LITE_ROOT") or os.environ.get("PROJECT_ROOT") or os.getcwd()
            if target_ws:
                payload["project"] = str(target_ws).replace("/", "-").strip("-")
                
        tool_map = {
            "analyze_impact": "detect_changes",
            "scan_topology": "get_architecture",
            "query_symbol_graph": "search_graph",
            "inspect_file": "get_code_snippet",
            "trace_dependencies": "trace_path",
            "get_operational_stats": "index_status"
        }
        actual_tool = tool_map.get(tool_name, tool_name)
        
        cmd = [str(self.bin_path), "cli", actual_tool, json.dumps(payload)]
        
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await process.communicate()
            
            if process.returncode != 0:
                error_msg = stderr.decode().strip()
                logger.error(f"CBM tool {actual_tool} failed: {error_msg}")
                raise RuntimeError(f"CBM error: {error_msg}")
                
            out_str = stdout.decode().strip()
            if not out_str:
                return {}
            return json.loads(out_str)
            
        except Exception as e:
            logger.error(f"Failed to execute CBM tool {actual_tool}: {e}")
            raise

cbm = CBMClient()
