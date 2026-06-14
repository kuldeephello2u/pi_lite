import subprocess
import json

res = subprocess.run([
    "python3", "scripts/rpc_probe.py",
    "--method", "inspect_file",
    "--params", json.dumps({"path": "/home/kuldeep/Desktop/code/option-chain-app/frontend/lib/providers/data_providers.g.dart"})
], capture_output=True, text=True)
print(res.stdout)
