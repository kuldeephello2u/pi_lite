import asyncio
import sys
import os

# Add the project root to sys.path
sys.path.append(os.getcwd())

from certifications.cold_boot import ColdBootCertification
from certifications.refactor_storm import RefactorStormCertification
from certifications.branch_churn import BranchChurnCertification

async def run_all_certifications():
    scenarios = [
        ColdBootCertification(),
        RefactorStormCertification(),
        BranchChurnCertification()
    ]
    
    print("🚀 [CERTIFIER] Initializing Pi Lite Operational Certification...")
    print("===============================================================")
    
    all_passed = True
    for scenario in scenarios:
        try:
            await scenario.run()
            if not scenario.results["passed"]:
                all_passed = False
        except Exception as e:
            print(f"💥 [CERTIFIER] Critical Failure in {scenario.name}: {e}")
            all_passed = False
            
    print("\n===============================================================")
    if all_passed:
        print("✅ [CERTIFIER] Pi Lite is OPERATIONALLY CERTIFIED.")
    else:
        print("❌ [CERTIFIER] Pi Lite failed one or more certification scenarios.")
    print("===============================================================")

if __name__ == "__main__":
    asyncio.run(run_all_certifications())
