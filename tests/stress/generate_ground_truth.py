import asyncio
import uuid
import time
import logging
import random
from mcp_server.mcp_bridge.fabric import fabric
from mcp_server.core.runtime.metrics import trace_logger
from mcp_server.handlers.policy import submit_outcome_raw
from mcp_server.handlers.perception import perceive_raw
from mcp_server.handlers.memory import self_healing_raw
from mcp_server.socket_config import get_socket_path
from mcp_server.config import PROJECT_ROOT

async def generate_ground_truth_v3():
    # Setup
    rpc_path = get_socket_path(PROJECT_ROOT, "rpc")
    stream_path = get_socket_path(PROJECT_ROOT, "stream")
    fabric.rpc.socket_path = rpc_path
    fabric.stream.socket_path = stream_path
    await fabric.ensure_started()
    
    print("🚀 [EXPERIMENT V4] Running 30 cycles with Semantic Alignment (V64)...")
    
    start_time = time.time()
    
    error_types = ["TypeError", "ImportError", "KeyError"]
    
    # 1. Run 30 Cycles
    for i in range(30):
        symbol = f"ExpSymbol_{i % 5}"
        err = error_types[i % 3] # Rotate error types
        
        trace_logger.record_tool("self_healing", random.uniform(50, 100))
        
        # Recall fix - passing context for semantic matching via perceive
        resp_full = await perceive_raw(file_path="exp_test.py", content=f"def {symbol}(): pass", context=err)
        resp = resp_full.get("healing_raw", {})
        
        # Behavioral Simulation
        suggestions = []
        for p in resp.get("path_suggestions", []):
            suggestions.extend(p.get("suggestions", []))
            
        applied = False
        if suggestions:
            # In reality, the developer sees all quick fixes and picks the one that matches the error
            err_mapped = err.lower().replace("error", "_error")
            best_match = None
            for s in suggestions:
                if s.get("issue_type") == err_mapped:
                    best_match = s
                    break
            
            if best_match is None:
                best_match = suggestions[0]

            print(f"DEBUG: best_match issue_type: {best_match.get('issue_type')} vs err_mapped: {err_mapped}")
            if best_match.get("issue_type") == err_mapped:
                if random.random() < 0.9: # High confidence match
                    await submit_outcome_raw(
                        rule_id="ExpRule",
                        success=True,
                        rationale=f"Applied {err} fix",
                        symbol_id=symbol,
                        fix_id=best_match.get("id", "mock_id"),
                        agent_id="local_dev"
                    )
                    applied = True

        if not applied:
            # Record New with explicit rationale
            await submit_outcome_raw(
                rule_id="ExpRule",
                success=True,
                rationale=f"Manual fix for {err}",
                changed_files=["exp_test.py"],
                suggested_patch={"line": i, "content": f"fix_{i}"},
                symbol_id=symbol,
                agent_id="local_dev"
            )

    # Output Final Metric Panel
    from mcp_server.tools.diagnostics import build_diagnostic_response
    
    summary = trace_logger.get_summary()
    try:
        rust_stats = await fabric.rpc.call("get_graph_stats", {})
    except:
        rust_stats = {}
        
    report = build_diagnostic_response({
        "metrics": summary,
        "rust_stats": rust_stats
    })
    
    print("\n" + report)
    print(f"\n📊 Total Experiment Time: {time.time() - start_time:.2f}s")

if __name__ == "__main__":
    asyncio.run(generate_ground_truth_v3())
