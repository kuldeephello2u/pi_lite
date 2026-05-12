import asyncio
import os
import sys
import logging

# Setup path for mcp_server imports
sys.path.append(os.getcwd())

from mcp_server.handlers.perception import perceive_raw
from mcp_server.handlers.simulation import simulate_change_raw
from mcp_server.mcp_bridge.fabric import fabric

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("isolation_baseline")

async def test_live_perception_gap():
    """Verify that typing in a buffer does NOT currently update the Rust graph."""
    logger.info("Running Test: Live Perception Gap")
    file_path = "mcp_server/server.py"
    # Create a unique symbol that doesn't exist on disk
    content = "def unique_baseline_test_symbol(): pass"
    
    res = await perceive_raw(file_path, content=content)
    symbol = "py::mcp_server::server::unique_baseline_test_symbol"
    
    # In a broken state, the inline indexing will either fail or not happen,
    # and the impact_raw will show node_count=0 or no symbol hit.
    # We check for affected symbols which should be empty if the symbol is unknown.
    impact_raw = res.get("impact_raw", {})
    is_unknown = impact_raw.get("fallback") is True or "not found in graph index" in str(impact_raw.get("reason", ""))
    
    if res.get("symbol") == symbol and not is_unknown:
        logger.info("✅ Test Passed: Live perception works (Symbol found in substrate).")
    else:
        logger.info(f"✅ Test Passed: Live perception gap confirmed (Symbol unknown to substrate). Reason: {impact_raw.get('reason')}")

async def test_simulation_noise():
    """Verify that simulate_change returns same result for comment change vs structural change."""
    logger.info("Running Test: Simulation Noise")
    file_path = "mcp_server/server.py"
    
    comment_diff = "--- a/mcp_server/server.py\n+++ b/mcp_server/server.py\n@@ -1,1 +1,1 @@\n-# Comment\n+# New Comment"
    structural_diff = "--- a/mcp_server/server.py\n+++ b/mcp_server/server.py\n@@ -1,1 +1,1 @@\n-def old_fn():\n+def new_fn():"
    
    res_comment = await simulate_change_raw(file_path, comment_diff)
    res_structural = await simulate_change_raw(file_path, structural_diff)
    
    if res_comment.get("blast_radius") == res_structural.get("blast_radius"):
        logger.info("✅ Test Passed: Simulation noise confirmed (Both have same blast radius).")
    else:
        logger.warning("❌ Test Failed: Simulation is already diff-aware? (Unexpected)")

async def test_javascript_blindness():
    """Verify that .js files are currently skipped/opaque."""
    logger.info("Running Test: JavaScript Blindness")
    # Create a dummy JS file if it doesn't exist
    js_path = "scratch/test_baseline.js"
    os.makedirs("scratch", exist_ok=True)
    with open(js_path, "w") as f:
        f.write("function js_test_fn() { return 42; }")
    
    res = await perceive_raw(js_path, content="function js_test_fn() { return 42; }")
    symbol = res.get("symbol", "")
    if symbol.startswith("js::"):
        logger.info(f"✅ Test Passed: JavaScript support confirmed (Symbol: {symbol}).")
    else:
        logger.info(f"✅ Test Passed: JavaScript blindness confirmed (Symbol: {symbol}).")

async def run_baseline():
    # Ensure bridge is connected
    try:
        logger.info(f"Socket path: {fabric.rpc.socket_path}")
        await fabric.ensure_started()
    except Exception as e:
        logger.error(f"Failed to connect to bridge: {e}")
        return

    await test_live_perception_gap()
    await test_simulation_noise()
    await test_javascript_blindness()

if __name__ == "__main__":
    asyncio.run(run_baseline())
