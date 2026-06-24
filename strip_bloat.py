import re

file_path = "/home/kuldeep/Desktop/code/pi_lite/mcp_server/server.py"
with open(file_path, "r") as f:
    content = f.read()

tools_to_prune = [
    "inspect_file",
    "get_topology_summary",
    "trace_service_flow",
    "run_verification",
    "suggest_verification_plan",
    "task_abandoned",
    "reboot_bridge",
    "preflight_batch",
    "scan_orphans"
]

for tool in tools_to_prune:
    pattern = rf"@mcp\.tool\(\)\nasync def {tool}\("
    content = re.sub(pattern, rf"async def {tool}(", content)

with open(file_path, "w") as f:
    f.write(content)
