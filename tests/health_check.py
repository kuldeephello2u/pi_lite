"""
Pi Lite — End-to-End Health Check
Tests all major subsystems in a single script.
"""
import asyncio
import os
import sys
import time
import json
import traceback

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))
os.environ.setdefault("PROJECT_ROOT", os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

PASS = "✅"
FAIL = "❌"
WARN = "⚠️ "
SEP  = "─" * 60

results = []

def record(section, name, ok, detail=""):
    status = PASS if ok else FAIL
    results.append((section, name, ok, detail))
    print(f"  {status}  {name}" + (f"  [{detail}]" if detail else ""))

async def run():
    from mcp_server.mcp_bridge.fabric import fabric
    from mcp_server.handlers.memory import self_healing_raw
    from mcp_server.handlers.policy import submit_outcome_raw
    from mcp_server.core.xray.patterns import pattern_manager
    from mcp_server.core.xray.issue_analyzer import IssueAnalyzer

    # ─── 1. SUBSTRATE CONNECTIVITY ──────────────────────────────────────────
    print(f"\n{SEP}")
    print("1. SUBSTRATE CONNECTIVITY")
    print(SEP)
    try:
        res = await fabric.rpc.call("heartbeat", {})
        ok = isinstance(res, dict) and res.get("status") == "ok"
        record("substrate", "Heartbeat", ok, res.get("status","?") if ok else str(res))
    except Exception as e:
        record("substrate", "Heartbeat", False, str(e))

    # ─── 2. FIX MEMORY (RECORD + RETRIEVE) ──────────────────────────────────
    print(f"\n{SEP}")
    print("2. FIX MEMORY — Record & Retrieve")
    print(SEP)
    fix_id = f"hc_fix_{int(time.time())}"
    try:
        rec = await fabric.rpc.call("record_fix", {
            "id": fix_id,
            "symbol_id": "health_check_symbol",
            "problem_pattern": "TypeError",
            "fix_summary": "Guard added",
            "files_changed": ["foo.py"],
            "embedding": [0.0] * 384,
            "timestamp": int(time.time()),
            "issue_type": "type_error",
            "suggested_patch": {"line": 5, "content": "if obj is None: return"},
            "success": True,
        })
        record("fix_memory", "record_fix RPC", rec is not None)
    except Exception as e:
        record("fix_memory", "record_fix RPC", False, str(e))

    try:
        hit = await fabric.rpc.call("get_fix_by_id", {"fix_id": fix_id})
        ok = hit is not None and hit.get("id") == fix_id
        record("fix_memory", "get_fix_by_id", ok, f"id={hit.get('id','?') if hit else 'None'}")
    except Exception as e:
        record("fix_memory", "get_fix_by_id", False, str(e))

    try:
        hits = await fabric.rpc.call("get_similar_fixes", {"symbol_id": "health_check_symbol"})
        ok = isinstance(hits, list) and len(hits) > 0
        record("fix_memory", "get_similar_fixes", ok, f"count={len(hits) if hits else 0}")
    except Exception as e:
        record("fix_memory", "get_similar_fixes", False, str(e))

    # ─── 3. SCORE UPDATE (EMA) ───────────────────────────────────────────────
    print(f"\n{SEP}")
    print("3. SCORING — EMA Update")
    print(SEP)
    try:
        for _ in range(4):
            await fabric.rpc.call("update_fix_score", {"fix_id": fix_id, "success": True})
        updated = await fabric.rpc.call("get_fix_by_id", {"fix_id": fix_id})
        ema = updated.get("score", {}).get("ema", 0) if updated else 0
        ok = ema > 0.5
        record("scoring", "EMA after 4 successes", ok, f"ema={ema:.3f}")
    except Exception as e:
        record("scoring", "EMA update", False, str(e))

    # ─── 4. ISSUE ANALYZER ──────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("4. ISSUE ANALYZER — Semantic Classification")
    print(SEP)
    cases = [
        ("TypeError: NoneType is not subscriptable", "type_error"),
        ("ImportError: cannot import name 'foo'", "import_error"),
        ("SyntaxError: unexpected indent", "syntax_error"),
        ("KeyError: 'missing_key'", "key_error"),
    ]
    for ctx, expected in cases:
        got = IssueAnalyzer.extract_issue_type(ctx)
        ok = got == expected
        record("issue_analyzer", f"Classify '{expected}'", ok, f"got={got}")

    # ─── 5. SELF-HEALING PIPELINE ────────────────────────────────────────────
    print(f"\n{SEP}")
    print("5. SELF-HEALING PIPELINE — End-to-End")
    print(SEP)
    try:
        result = await self_healing_raw(
            symbol="health_check_symbol",
            context="TypeError: NoneType is not subscriptable"
        )
        ok = isinstance(result, dict) and "path_suggestions" in result
        suggestions = result["path_suggestions"][0]["suggestions"] if ok else []
        record("pipeline", "self_healing_raw returns dict", ok)
        record("pipeline", "Has suggestions", len(suggestions) > 0, f"count={len(suggestions)}")
        if suggestions:
            top = suggestions[0]
            record("pipeline", "Top suggestion has score", "_final_score" in top, f"score={top.get('_final_score', '?'):.3f}" if "_final_score" in top else "missing")
    except Exception as e:
        record("pipeline", "self_healing_raw", False, str(e))
        traceback.print_exc()

    # ─── 6. PATTERN SYSTEM ───────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("6. PATTERN SYSTEM — Lifecycle")
    print(SEP)
    # Clean state for this test
    test_key = "type_error:if <VAR> is None: return"
    original_patterns = dict(pattern_manager.patterns)
    pattern_manager.patterns = {}

    # Simulate 3 successful promotions
    fix_data = {"issue_type": "type_error", "patch": {"line": 1, "content": "if obj is None: return"}}
    score_data = {"successes": 3, "ema": 0.75}
    pattern_manager.record_outcome(fix_data, score_data)
    pats = pattern_manager.get_patterns("type_error")
    record("patterns", "Pattern promoted after 3 successes", len(pats) >= 1, f"count={len(pats)}")

    if pats:
        key = pats[0]["key"]
        conf_before = pats[0]["confidence"]
        pattern_manager.record_pattern_use(key, success=True)
        conf_after = pattern_manager.patterns[key]["confidence"]
        record("patterns", "Reinforcement increases confidence", conf_after > conf_before, f"{conf_before:.3f}→{conf_after:.3f}")

        pattern_manager.record_pattern_use(key, success=False)
        conf_suppressed = pattern_manager.patterns[key]["confidence"]
        record("patterns", "Suppression decreases confidence", conf_suppressed < conf_after, f"{conf_after:.3f}→{conf_suppressed:.3f}")

        instantiated = pattern_manager.instantiate(pats[0], {"symbol_name": "my_data"})
        record("patterns", "Pattern instantiation", "my_data" in instantiated, f"'{instantiated}'")

    pattern_manager.patterns = original_patterns

    # ─── 7. GOVERNANCE ───────────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("7. GOVERNANCE — Outcome Submission")
    print(SEP)
    try:
        gov_res = await submit_outcome_raw(
            rule_id=f"hc_rule_{int(time.time())}",
            success=True,
            rationale="Health check validation",
            suggested_patch={"line": 5, "content": "if obj is None: return"},
            symbol_id="health_check_symbol",
            fix_id=fix_id
        )
        ok = gov_res is not None
        record("policy", "submit_outcome_raw", ok, str(gov_res)[:60] if ok else "None")
    except Exception as e:
        record("policy", "submit_outcome_raw", False, str(e))

    # ─── 8. IMPACT ANALYSIS ──────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("8. IMPACT ANALYSIS — Graph Engine")
    print(SEP)
    try:
        # Index the project root first
        idx = await fabric.rpc.call("index_directory", {"path": os.environ["PROJECT_ROOT"]})
        record("impact", "index_directory", idx is not None)

        stats = await fabric.rpc.call("get_graph_stats", {})
        node_count = stats.get("node_count", 0) if stats else 0
        record("impact", "get_graph_stats", stats is not None, f"nodes={node_count}")
    except Exception as e:
        record("impact", "Graph engine", False, str(e))

    # ─── SUMMARY ─────────────────────────────────────────────────────────────
    print(f"\n{SEP}")
    print("SUMMARY")
    print(SEP)
    total = len(results)
    passed = sum(1 for _, _, ok, _ in results if ok)
    failed = total - passed

    for section, name, ok, detail in results:
        status = PASS if ok else FAIL
        print(f"  {status}  [{section}] {name}" + (f"  → {detail}" if detail else ""))

    print(f"\n{'─'*60}")
    print(f"  Total: {total}  |  Passed: {passed}  |  Failed: {failed}")
    score_pct = int(100 * passed / total) if total else 0
    print(f"  Health Score: {score_pct}%")
    print(SEP)

    if failed > 0:
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(run())
