import asyncio
import os
import sys
import json
import time
import subprocess

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))
os.environ["PROJECT_ROOT"] = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../'))
os.environ["PYTHONPATH"] = os.environ.get("PYTHONPATH", "") + ":" + os.environ["PROJECT_ROOT"]

from mcp_server.core.xray.patterns import pattern_manager
from mcp_server.handlers.memory import self_healing_raw
from mcp_server.handlers.feedback import record_outcome_raw
from mcp_server.mcp_bridge.fabric import fabric

async def test_pattern_transfer_demo():
    print("🚀 Running Pattern Transfer Demo...\n")
    
    # Ensure substrate is clean
    if os.path.exists(pattern_manager.data_path):
        os.remove(pattern_manager.data_path)
    pattern_manager.patterns = {}
    
    # Phase 1: Training
    print("Phase 1: Training (3 successful fixes)...")
    for i in range(3):
        symbol = f"trained_symbol_{i}"
        fix_id = f"fix_type_error_{i}"
        await fabric.rpc.call("record_fix", {
            "id": fix_id,
            "symbol_id": symbol,
            "problem_pattern": "TypeError",
            "fix_summary": "Added null guard",
            "files_changed": ["test.py"],
            "embedding": [0.0] * 384,
            "timestamp": int(time.time()),
            "issue_type": "type_error",
            "suggested_patch": {"line": 10, "content": "if data is None: return"},
            "success": True
        })
        
        # Now submit outcome to trigger promotion
        await record_outcome_raw(
            rule_id=f"rule_{i}",
            success=True,
            rationale="Added null guard for NoneType",
            suggested_patch={"line": 10, "content": "if data is None: return"},
            symbol_id=symbol,
            fix_id=fix_id
        )
        # Give it more successes to hit the threshold (>=3)
        for j in range(2):
            await fabric.rpc.call("update_fix_score", {"fix_id": fix_id, "success": True})
        
        # Final one to trigger promotion
        await record_outcome_raw(
            rule_id=f"rule_{i}",
            success=True,
            rationale="Added null guard for NoneType",
            suggested_patch={"line": 10, "content": "if data is None: return"},
            symbol_id=symbol,
            fix_id=fix_id
        )

    pats = pattern_manager.get_patterns("type_error")
    assert len(pats) >= 1, f"Pattern should have emerged! Found: {len(pats)}"
    print(f"✅ Pattern Abstracted: {pats[0]['template']}")
    
    # Phase 2: Transfer
    print("\nPhase 2: Pattern Transfer (Cold-Start)...")
    new_symbol = "new_cold_start_symbol"
    # We need to ensure IssueAnalyzer detects type_error from context
    context = "TypeError: 'NoneType' object is not subscriptable"
    
    # For the fallback to trigger, we need 0 specific hits.
    # self_healing_raw calls get_similar_fixes. 
    # Since new_symbol is unknown, it should return 0 hits.
    
    suggestions_raw = await self_healing_raw(
        symbol=new_symbol,
        context=context
    )
    suggestions = suggestions_raw["path_suggestions"][0]["suggestions"]
    
    pattern_sug = next((s for s in suggestions if s.get("node") == "Pattern"), None)
    assert pattern_sug is not None, "Pattern should be suggested as fallback!"
    print(f"✅ Pattern Suggested for {new_symbol}:")
    print(f"   Fix: {pattern_sug['fix']}")
    print(f"   Score: {pattern_sug['_final_score']:.3f}")
    
    # Phase 3: Reinforcement
    print("\nPhase 3: Reinforcement...")
    prev_conf = pats[0]["confidence"]
    await record_outcome_raw(
        rule_id="pattern_use_rule",
        success=True,
        rationale="Pattern fix worked",
        symbol_id=new_symbol,
        fix_id=pattern_sug["fix_id"]
    )
    
    pats_updated = pattern_manager.get_patterns("type_error")
    print(f"✅ Pattern Confidence: {prev_conf:.3f} -> {pats_updated[0]['confidence']:.3f}")
    assert pats_updated[0]["confidence"] > prev_conf
    
    # Phase 4: Proven Fix vs Pattern
    print("\nPhase 4: Proven Fix vs Pattern...")
    proven_symbol = "symbol_proven"
    proven_fix_id = "proven_fix_high_ema"
    # Record and boost a specific fix
    await fabric.rpc.call("record_fix", {
        "id": proven_fix_id,
        "symbol_id": proven_symbol,
        "problem_pattern": "TypeError",
        "fix_summary": "Specific fix",
        "files_changed": ["test.py"],
        "embedding": [0.0] * 384,
        "timestamp": int(time.time()),
        "issue_type": "type_error",
        "suggested_patch": {"line": 1, "content": "special_fix()"},
        "success": True
    })
    for _ in range(10): # High EMA
        await fabric.rpc.call("update_fix_score", {"fix_id": proven_fix_id, "success": True})
        
    sugs_proven_raw = await self_healing_raw(symbol=proven_symbol, context=context)
    sugs_proven = sugs_proven_raw["path_suggestions"][0]["suggestions"]
    top_sug = sugs_proven[0]
    print(f"Top Suggestion for {proven_symbol}: {top_sug['node']} (Score: {top_sug['_final_score']:.3f})")
    assert top_sug["node"] != "Pattern", "Specific proven fix should outrank pattern!"
    print("✅ Proven Fix Correctly Wins!")
    
    print("\n🚀 Pattern Transfer Demo Successful!")

if __name__ == "__main__":
    # Note: This requires a running substrate.
    asyncio.run(test_pattern_transfer_demo())
