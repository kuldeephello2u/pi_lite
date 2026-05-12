import asyncio
import logging
from mcp_server.mcp_bridge.fabric import fabric
from mcp_server.rpc_client import HardenStreamClient
from mcp_server.handlers.simulation import simulate_change_raw

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_diff_sensitivity")

import os

async def test_diff_sensitivity():
    socket_path = os.getenv("PI_LITE_RPC_SOCKET")
    if socket_path:
        fabric.rpc.socket_path = socket_path
        # Reset pool to use new path
        fabric.rpc.pool = [HardenStreamClient(socket_path) for _ in range(fabric.rpc.size)]
    
    await fabric.ensure_started()
    
    file_path = "sensitivity_test.py"
    content = """
def alpha():
    # This is a critical function
    return 42

def beta():
    # This function depends on alpha
    return alpha() + 1
"""
    
    # 1. Index the file
    logger.info("Indexing test file...")
    await fabric.rpc.call("index_content_inline", {"file_path": file_path, "content": content})
    
    # 2. Simulate a comment change in alpha
    logger.info("Simulating comment change in alpha...")
    comment_change = """
def alpha():
    # This is a critical function (REFINED COMMENT)
    return 42

def beta():
    # This function depends on alpha
    return alpha() + 1
"""
    res = await simulate_change_raw(file_path, comment_change)
    
    # Extract blast radius from signals or data
    blast_radius = 0
    for signal in res.get("signals", []):
        if signal.get("kind") == "Impact":
            msg = signal.get("message", "")
            if "Blast radius:" in msg:
                blast_radius = int(msg.split("Blast radius:")[1].split()[0])
    
    logger.info(f"Blast Radius (Comment Change): {blast_radius}")
    
    if blast_radius == 0:
        logger.info("✅ SUCCESS: Comment change correctly ignored (Blast Radius = 0)")
    else:
        logger.error(f"❌ FAILURE: Comment change triggered impact (Blast Radius = {blast_radius})")

    # 3. Simulate a logic change in alpha
    logger.info("Simulating logic change in alpha...")
    logic_change = """
def alpha():
    # This is a critical function
    return 43

def beta():
    # This function depends on alpha
    return alpha() + 1
"""
    res_logic = await simulate_change_raw(file_path, logic_change)
    
    blast_radius_logic = 0
    for signal in res_logic.get("signals", []):
        if signal.get("kind") == "Impact":
            msg = signal.get("message", "")
            if "Blast radius:" in msg:
                blast_radius_logic = int(msg.split("Blast radius:")[1].split()[0])
                
    logger.info(f"Blast Radius (Logic Change): {blast_radius_logic}")
    
    if blast_radius_logic > 0:
        logger.info(f"✅ SUCCESS: Logic change detected impact (Blast Radius = {blast_radius_logic})")
    else:
        logger.error("❌ FAILURE: Logic change ignored!")

    # 4. Simulate a UNIFIED DIFF (comment only)
    logger.info("Simulating Unified Diff (comment only)...")
    unified_diff = f"""--- {file_path}
+++ {file_path}
@@ -1,6 +1,6 @@
 
 def alpha():
-    # This is a critical function
+    # This is a critical function (DIFF COMMENT)
     return 42
 
 def beta():"""
    
    res_diff = await simulate_change_raw(file_path, unified_diff)
    
    blast_radius_diff = 0
    for signal in res_diff.get("signals", []):
        if signal.get("kind") == "Impact":
            msg = signal.get("message", "")
            if "Blast radius:" in msg:
                blast_radius_diff = int(msg.split("Blast radius:")[1].split()[0])
                
    logger.info(f"Blast Radius (Unified Diff Comment): {blast_radius_diff}")
    
    if blast_radius_diff == 0:
         logger.info("✅ SUCCESS: Unified Diff comment change correctly ignored")
    else:
         logger.error(f"❌ FAILURE: Unified Diff comment change triggered impact (Blast Radius = {blast_radius_diff})")

if __name__ == "__main__":
    asyncio.run(test_diff_sensitivity())
