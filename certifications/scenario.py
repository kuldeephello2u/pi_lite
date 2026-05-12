import os
import json
import asyncio
import time
from typing import Dict, Any, List
from mcp_server.rpc_client import RPCClient

class OperatorScenario:
    """
    Base class for Human-Path Operational Certifications.
    Simulates a developer's interaction with the IDE + Substrate.
    """
    def __init__(self, name: str, socket_path: str = "/tmp/pi_lite_xray.sock"):
        self.name = name
        self.socket_path = socket_path
        self.client = RPCClient(socket_path)
        self.root = "/home/kuldeep/Desktop/code/pi_lite"
        self.results = {
            "name": name,
            "passed": False,
            "metrics": {},
            "events": []
        }

    async def setup(self):
        print(f"\n🎭 [SCENARIO] Starting: {self.name}")
        await self.client.connect()

    async def teardown(self):
        await self.client.disconnect()
        print(f"🏁 [SCENARIO] Finished: {self.name} | Passed: {self.results['passed']}")

    async def wait_for_settled(self, timeout: int = 60, min_nodes: int = 0):
        """Wait for the substrate to reach 0 lag and stable node count."""
        start = time.time()
        last_nodes = -1
        stable_count = 0
        
        while time.time() - start < timeout:
            res = await self.client.call("get_status", {})
            if not res:
                print(f"  ⚠️ get_status returned empty result")
                await asyncio.sleep(1)
                continue
                
            # [V6.0] Handle architected StandardResponses
            data = res.get("data", res) if isinstance(res, dict) else {}
            
            lag = data.get("generation_lag", 0)
            repair = data.get("repair_queue_depth", 0)
            nodes = data.get("node_count", 0)
            cog_status = data.get("xray", {}).get("status", "Unknown")
            
            if lag == 0 and repair == 0 and nodes >= min_nodes and cog_status == "Healthy":
                if nodes == last_nodes:
                    stable_count += 1
                else:
                    stable_count = 0
                
                if stable_count >= 2: # Must be stable for 2 consecutive checks
                    return True
            
            last_nodes = nodes
            await asyncio.sleep(1)
        return False

    async def simulate_human_edit(self, file_path: str, content: str):
        """Simulates a file save and triggers a perceive call."""
        abs_path = os.path.join(self.root, file_path)
        with open(abs_path, 'w') as f:
            f.write(content)
        
        # Trigger the RPC call that the extension would trigger
        return await self.client.call("perceive", {
            "intent": "save",
            "file_path": abs_path,
            "content": content,
            "content_hash": "simulated_hash",
            "event_id": int(time.time())
        })

    def log_event(self, message: str):
        print(f"  • {message}")
        self.results["events"].append(message)

    async def run(self):
        raise NotImplementedError()
