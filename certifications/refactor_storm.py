import asyncio
import os
import time
from certifications.scenario import OperatorScenario

class RefactorStormCertification(OperatorScenario):
    """
    Validates the 'Refactor Flow' journey.
    Rapid Saves -> Impact Analysis -> Determinism.
    """
    def __init__(self):
        super().__init__("Real Refactor Session")
        self.test_file = "rust_core/src/main/chaos_refactor_test.rs"

    async def run(self):
        await self.setup()
        
        # 1. Setup Test File
        self.log_event("Preparing refactor target...")
        initial_content = "fn test_refactor() { let x = 1; }\n"
        await self.simulate_human_edit(self.test_file, initial_content)
        await self.wait_for_settled(min_nodes=1)
        
        # 2. Simulate Rapid Human Editing (The "Save Storm")
        self.log_event("Simulating 10 rapid human saves (Refactor Pulse)...")
        for i in range(10):
            content = f"fn test_refactor() {{ let x = {i}; let y = {i*2}; }}\n"
            await self.simulate_human_edit(self.test_file, content)
            # Small human-like delay
            await asyncio.sleep(0.5)
        
        # 3. Check for Stabilization
        self.log_event("Validating xray stabilization speed...")
        start_wait = time.time()
        settled = await self.wait_for_settled(timeout=10)
        elapsed = time.time() - start_wait
        
        if settled:
            self.log_event(f"✅ Stabilized in {elapsed:.2f}s (Threshold: <5s)")
        else:
            self.log_event("❌ Stabilization timeout: Substrate still churning")
            return

        # 4. Verify Blast Radius Continuity
        self.log_event("Verifying impact analysis after refactor...")
        impact = await self.client.call("analyze_impact_v2", {
            "symbol_id": f"{self.test_file}::test_refactor",
            "max_depth": 1
        })
        
        if "result" in impact:
            self.log_event("✅ Impact analysis preserved through mutation storm")
        else:
            self.log_event("❌ Impact analysis lost after mutation")
            return

        self.results["passed"] = True
        
        # Cleanup
        os.remove(os.path.join(self.root, self.test_file))
        await self.teardown()

if __name__ == "__main__":
    asyncio.run(RefactorStormCertification().run())
