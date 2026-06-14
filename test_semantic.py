import json
import subprocess
from time import sleep

# Wait for pi lite to be fully up if needed
sleep(1)

# Ingest Runtime Topology
rt_payload = {
    "nodes": [
        {"id": "OptionChainNotifier", "kind": "Provider"},
        {"id": "GreeksProvider", "kind": "Provider"}
    ],
    "edges": [
        {"source": "OptionChainNotifier", "destination": "GreeksProvider", "update_count": 10, "latency_ms": 0.5}
    ],
    "weights": {}
}

res1 = subprocess.run([
    "python3", "scripts/rpc_probe.py",
    "--method", "ingest_runtime_topology",
    "--params", json.dumps(rt_payload)
], capture_output=True, text=True)

print("Ingest Response:", res1.stdout)

# Predict Guidance
pred_payload = {
    "blast_radius": "core_math",
    "history": [
        {
            "commit": "A",
            "replay_fps": 60.0,
            "provider_fanout": 10,
            "fanout_nodes": {},
            "edges": {"OptionChainNotifier->GreeksProvider": 10}
        },
        {
            "commit": "B",
            "replay_fps": 50.0,
            "provider_fanout": 20,
            "fanout_nodes": {},
            "edges": {"OptionChainNotifier->GreeksProvider": 40}
        }
    ]
}

res2 = subprocess.run([
    "python3", "scripts/rpc_probe.py",
    "--method", "predict_guidance",
    "--params", json.dumps(pred_payload)
], capture_output=True, text=True)

print("Prediction Response:", res2.stdout)
