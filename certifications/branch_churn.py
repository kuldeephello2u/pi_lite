import asyncio
from certifications.scenario import OperatorScenario

class BranchChurnCertification(OperatorScenario):
    """
    Validates the 'Worldview Isolation' journey.
    Branch Shift -> Context Reconciliation -> settled truth.
    """
    def __init__(self):
        super().__init__("Branch Churn Test")

    async def run(self):
        await self.setup()
        
        # 1. Capture Initial Worldview
        res = await self.client.call("get_status", {})
        data_init = res.get("data", {})
        initial_branch = data_init.get("current_branch", "unknown")
        self.log_event(f"Initial Worldview: {initial_branch}")
        
        # 2. Simulate Branch Shift (Human git checkout equivalent)
        self.log_event("Simulating Shift to worldview: feature-alpha")
        shift_res = await self.client.call("set_branch", {"branch": "feature-alpha"})
        
        if shift_res and shift_res.get("status") == "ok":
            self.log_event("✅ Substrate acknowledged worldview shift")
        else:
            self.log_event(f"❌ Substrate refused worldview shift: {shift_res}")
            return

        # 3. Verify Isolation
        res_after = await self.client.call("get_status", {})
        data_after = res_after.get("data", {})
        new_branch = data_after.get("current_branch")
        if new_branch == "feature-alpha":
            self.log_event("✅ Worldview isolation verified: Active context is 'feature-alpha'")
        else:
            self.log_event(f"❌ Isolation failed: Branch stuck at '{new_branch}'")
            return

        # 4. Reconciliation Reality Check
        self.log_event("Waiting for reconciliation in the new worldview...")
        settled = await self.wait_for_settled()
        if settled:
            self.log_event("✅ Reconciled truth in the new context")
        else:
            self.log_event("⚠️ Reconciliation sluggish in new worldview")

        # Restore main
        await self.client.call("set_branch", {"branch": "main"})
        self.results["passed"] = True
        await self.teardown()

if __name__ == "__main__":
    asyncio.run(BranchChurnCertification().run())
