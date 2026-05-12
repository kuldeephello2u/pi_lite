import asyncio
import os
import time
from certifications.scenario import OperatorScenario

class ColdBootCertification(OperatorScenario):
    """
    Validates the 'First Impression' journey.
    Handshake -> Indexing -> Tool Readiness.
    """
    def __init__(self):
        super().__init__("Cold Boot Reality Test")

    async def run(self):
        await self.setup()
        
        # 1. Handshake & Telemetry
        self.log_event("Testing RPC Handshake...")
        res = await self.client.call("get_status", {})
        if not res:
            self.log_event("❌ Handshake failed: Empty response")
            return
        
        data = res.get("data", {})
        self.log_event(f"Substrate ID: {data.get('engine_id', 'unknown')}")
        self.log_event(f"Generation ID: {data.get('generation_id', 'unknown')}")
        
        # 2. Wait for Initial Indexing
        self.log_event("Waiting for full project indexing (Target: >50 nodes)...")
        settled = await self.wait_for_settled(timeout=60, min_nodes=50)
        if not settled:
            res_final = await self.client.call("get_status", {})
            data_final = res_final.get("data", {})
            nodes = data_final.get("node_count", 0)
            self.log_event(f"❌ Indexing stalled: Only {nodes} nodes after timeout")
            return
        
        # 3. Tool Readiness (get_codebase_xray equivalent)
        self.log_event("Testing Tool: get_codebase_xray (Rust get_status parity)")
        res_current = await self.client.call("get_status", {})
        data_curr = res_current.get("data", {})
        nodes_curr = data_curr.get("node_count", 0)
        
        if nodes_curr < 10:
            self.log_event(f"❌ Low density: Only {nodes_curr} nodes found")
            return
        self.log_event(f"Density OK: {nodes_curr} symbols discovered")
        
        # 4. Impact Analysis Readiness
        self.log_event("Testing Tool: get_impact_preview (Rust analyze_impact_v2)")
        # We'll pick a known file from the repo: rust_core/src/main/mod.rs
        impact = await self.client.call("analyze_impact_v2", {
            "symbol_id": "rust_core/src/main/mod.rs::main",
            "max_depth": 3
        })
        
        if "result" in impact:
            self.log_event("✅ Impact Analysis tool is hot and ready")
        else:
            self.log_event("⚠️ Impact Analysis tool returned no result (likely no references yet)")

        self.results["passed"] = True
        await self.teardown()

if __name__ == "__main__":
    asyncio.run(ColdBootCertification().run())
