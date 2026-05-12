import asyncio
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

from mcp_server.core.xray.ingestion import ingestor

async def test_multi_candidate_ranking():
    print("🧪 Running Multi-Candidate Ranking Test...\n")
    
    current_issue = "import_error"
    
    # Simulate a scenario with 2 valid fixes for the same issue
    # Fix A: Older, but highly successful (proven pattern)
    # Fix B: Newer, but untested
    # Fix C: Wrong issue type (should be penalized heavily)
    
    hits = [
        {
            "node": "SomeSymbol",
            "fix": "Fix A (Proven)",
            "timestamp": 1000, # Old
            "path_depth": 1,
            "confidence": 0.8,
            "issue_type": "import_error",
            "score": {"ema": 0.9, "successes": 5, "failures": 0, "ignored": 0}
        },
        {
            "node": "SomeSymbol",
            "fix": "Fix B (New)",
            "timestamp": 2000, # New
            "path_depth": 1,
            "confidence": 0.8, # Increased
            "issue_type": "import_error",
            "score": {"ema": 0.8, "successes": 0, "failures": 0, "ignored": 0}
        },
        {
            "node": "SomeSymbol",
            "fix": "Fix C (Wrong Context)",
            "timestamp": 2000, # New
            "path_depth": 1,
            "confidence": 0.9,
            "issue_type": "type_error", # Mismatch
            "score": {"ema": 0.9, "successes": 5, "failures": 0, "ignored": 0}
        }
    ]
    
    # 1. Test ranking sort order
    ranked = ingestor.rank_and_filter_suggestions(
        hits,
        limit=3,
        current_issue=current_issue
    )
    
    print("Ranking Order:")
    for i, r in enumerate(ranked):
        print(f"#{i+1}: {r.get('fix')} (Score: {r.get('_final_score', 0):.3f})")
        
    assert ranked[0]["fix"] == "Fix A (Proven)", "Fix A should win due to high EMA!"
    assert ranked[1]["fix"] == "Fix B (New)", "Fix B should be second!"
    assert len(ranked) == 2, "Fix C should have been completely filtered out due to context penalty!"
    
    # 2. Test Synthesis (Composition)
    from mcp_server.core.xray.synthesis import synthesize
    
    # Case: Compatible Fixes (Different lines, same issue)
    fix_a = ranked[0]
    fix_b = ranked[1] # Both are import_error
    
    # Force fix_b to be on a different line within distance 30
    fix_b["patch"] = {"line": 20, "content": "import sys"}
    fix_a["patch"] = {"line": 10, "content": "import os"}
    
    composed = synthesize(fix_a, [fix_a, fix_b], current_issue)
    
    print(f"\nSynthesis Test (Compatible):")
    print(f"Result: {composed.get('fix')}")
    assert composed != fix_a, "Synthesis should have occurred!"
    assert len(composed["patch"]) == 2, "Should have 2 patches!"
    
    # Case: Incompatible Fixes (Overlapping lines)
    fix_b["patch"]["line"] = 10 
    rejected = synthesize(fix_a, [fix_a, fix_b], current_issue)
    print(f"Synthesis Test (Overlapping): Result == Base? {rejected == fix_a}")
    assert rejected == fix_a, "Synthesis should have been rejected due to overlap!"
    
    # Case: Far apart lines (False Synthesis Rejection)
    fix_b["patch"]["line"] = 100 # Distance 90 > 30
    rejected_far = synthesize(fix_a, [fix_a, fix_b], current_issue)
    print(f"Synthesis Test (Too Far): Result == Base? {rejected_far == fix_a}")
    assert rejected_far == fix_a, "Synthesis should have been rejected due to line distance > 30!"
    
    print("\n✅ Multi-Candidate & Synthesis Tests Passed!")

if __name__ == "__main__":
    asyncio.run(test_multi_candidate_ranking())
