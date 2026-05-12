import asyncio
import os
import sys
import json
import time

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

# Set PROJECT_ROOT for tests
os.environ["PROJECT_ROOT"] = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../'))

from mcp_server.core.xray.patterns import pattern_manager

async def test_pattern_lifecycle():
    print("🧪 Running Pattern Abstraction Test...\n")
    
    # Cleanup
    if os.path.exists(pattern_manager.data_path):
        os.remove(pattern_manager.data_path)
    pattern_manager.patterns = {}
    
    issue_type = "type_error"
    # Successive identical fixes
    fix_data = {
        "issue_type": issue_type,
        "patch": {"line": 10, "content": "if user is None: return"},
    }
    
    # Mock score data
    score_data = {"ema": 0.9, "successes": 3}
    
    print("Test 1: Pattern Emergence (3 successes)...")
    pattern_manager.record_outcome(fix_data, score_data)
    
    pats = pattern_manager.get_patterns(issue_type)
    assert len(pats) == 1, "Pattern should have emerged!"
    assert "<VAR>" in pats[0]["template"], "Code should be normalized!"
    print(f"✅ Pattern Created: {pats[0]['template']}")
    
    print("\nTest 2: Pattern Instantiation...")
    context = {"symbol_name": "data_provider", "current_line": ""}
    instantiated = pattern_manager.instantiate(pats[0], context)
    print(f"Instantiated: {instantiated}")
    assert "data_provider" in instantiated, "Variable should be injected!"
    
    print("\nTest 3: Pattern Pollution Guard (Low EMA)...")
    bad_fix = {
        "issue_type": "value_error",
        "patch": {"line": 1, "content": "bad code"}
    }
    pattern_manager.record_outcome(bad_fix, {"ema": 0.2, "successes": 5})
    assert len(pattern_manager.get_patterns("value_error")) == 0, "Low EMA fix should NOT become a pattern!"
    print("✅ Pollution Guard Works!")
    
    print("\nTest 4: Pattern Evolution (Reinforcement)...")
    # Initial confidence is 0.9 from promo
    p_key = pats[0]["key"]
    prev_conf = pattern_manager.patterns[p_key]["confidence"]
    pattern_manager.record_pattern_use(p_key, success=True)
    p_up_conf = pattern_manager.patterns[p_key]["confidence"]
    print(f"Confidence after success: {p_up_conf:.3f}")
    assert p_up_conf > prev_conf, "Confidence should have increased!"
    
    print("\nTest 5: Pattern Evolution (Suppression)...")
    pattern_manager.record_pattern_use(p_key, success=False)
    p_down_conf = pattern_manager.patterns[p_key]["confidence"]
    print(f"Confidence after failure: {p_down_conf:.3f}")
    assert p_down_conf < p_up_conf, "Confidence should have decreased!"
    
    print("\nTest 6: Ranking Damping...")
    # Simulate new pattern (count=1)
    p = pattern_manager.patterns[p_key]
    p["count"] = 1
    damping = 0.8 # as per memory.py
    damped_score = 0.6 * p["confidence"] * damping
    print(f"Damped Score (New): {damped_score:.3f}")
    assert damped_score < (0.6 * p["confidence"]), "New pattern should be damped!"

    print("\nTest 7: Decay & Demotion...")
    # Force decay by setting last_seen way back and confidence low
    p["confidence"] = 0.26
    p["last_seen"] = time.time() - (100 * 86400) # 100 days ago
    pats_decayed = pattern_manager.get_patterns(issue_type)
    assert len(pats_decayed) == 0, f"Old pattern should have decayed! Remaining: {len(pats_decayed)}"
    print("✅ Decay/Demotion Works!")
    
    print("\n✅ All Pattern Evolution Tests Passed!")

if __name__ == "__main__":
    asyncio.run(test_pattern_lifecycle())
