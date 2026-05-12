import asyncio
import os
import json
from mcp_server.mcp_bridge.fabric import fabric

async def main():
    status_path = "mcp_server/data/status.json"
    os.makedirs(os.path.dirname(status_path), exist_ok=True)
    fabric.rpc.socket_path = "/run/user/1000/pi_lite_default_71e06dd8ed39.sock"
    
    print(f"📡 Metrics Emitter started. Monitoring {fabric.rpc.socket_path}")
    while True:
        try:
            metrics = await fabric.rpc.call("get_metrics", {}, timeout=2.0)
            with open(status_path, "w") as f:
                json.dump(metrics, f)
            print(f"✅ Status updated: {metrics.get('indexing', {})}")
        except Exception as e:
            print(f"❌ Error: {e}")
        await asyncio.sleep(2)

if __name__ == "__main__":
    asyncio.run(main())
