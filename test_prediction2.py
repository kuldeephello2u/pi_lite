import json
import subprocess
from time import perf_counter

payload = {
    "blast_radius": "core_math",
    "history": [
        {
            "commit": "A",
            "replay_fps": 60.0,
            "provider_fanout": 10,
            "fanout_nodes": {},
            "edges": {"A->B": 10}
        },
        {
            "commit": "B",
            "replay_fps": 50.0,
            "provider_fanout": 20,
            "fanout_nodes": {},
            "edges": {"A->B": 40}
        }
    ]
}

res = subprocess.run([
    "python3", "scripts/rpc_probe.py", 
    "--method", "predict_guidance", 
    "--params", json.dumps(payload)
], capture_output=True, text=True)

print(res.stdout)
print(res.stderr)
