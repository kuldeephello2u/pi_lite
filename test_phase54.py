import os
import json
import subprocess
from time import sleep

history_file = "/home/kuldeep/Desktop/code/option-chain-app/.pi_lite/runtime_graph_history.jsonl"
if os.path.exists(history_file):
    os.remove(history_file)

def ingest(payload):
    res = subprocess.run([
        "python3", "scripts/rpc_probe.py",
        "--method", "ingest_runtime_topology",
        "--params", json.dumps(payload)
    ], capture_output=True, text=True)
    return res.stdout

# Snapshot 1: Normal
print("Ingesting Snapshot 1...")
ingest({
    "nodes": [
        {"id": "OptionChainNotifier", "kind": "Provider", "category": "State", "blast_radius": "production"},
        {"id": "GreeksProvider", "kind": "Provider", "category": "Core Math", "blast_radius": "core_math"},
        {"id": "OptionChainGrid", "kind": "Widget", "category": "Presentation", "blast_radius": "production"},
        {"id": "UpstoxFeedClient", "kind": "Unknown", "category": "Data Ingestion", "blast_radius": "production"}
    ],
    "edges": [
        {"source": "UpstoxFeedClient", "destination": "OptionChainNotifier", "update_count": 10, "latency_ms": 1.0},
        {"source": "OptionChainNotifier", "destination": "GreeksProvider", "update_count": 10, "latency_ms": 1.0},
        {"source": "OptionChainNotifier", "destination": "OptionChainGrid", "update_count": 5, "latency_ms": 5.0},
        {"source": "GreeksProvider", "destination": "OptionChainGrid", "update_count": 1, "latency_ms": 1.0}
    ],
    "weights": {}
})

sleep(1)

# Snapshot 2: Boundary Violation + Blast Radius Expansion + Surge
print("Ingesting Snapshot 2...")
ingest({
    "nodes": [
        {"id": "OptionChainNotifier", "kind": "Provider", "category": "State", "blast_radius": "production"},
        {"id": "GreeksProvider", "kind": "Provider", "category": "Core Math", "blast_radius": "core_math"},
        {"id": "OptionChainGrid", "kind": "Widget", "category": "Presentation", "blast_radius": "production"},
        {"id": "UpstoxFeedClient", "kind": "Unknown", "category": "Data Ingestion", "blast_radius": "production"}
    ],
    "edges": [
        {"source": "UpstoxFeedClient", "destination": "OptionChainNotifier", "update_count": 10, "latency_ms": 1.0},
        {"source": "OptionChainNotifier", "destination": "GreeksProvider", "update_count": 40, "latency_ms": 1.0}, # Surge of +30 updates!
        {"source": "OptionChainNotifier", "destination": "OptionChainGrid", "update_count": 5, "latency_ms": 5.0},
        # THE VIOLATION: Feed bypassing State and directly triggering UI
        {"source": "UpstoxFeedClient", "destination": "OptionChainGrid", "update_count": 20, "latency_ms": 0.5},
        # THE EXPANSION: core_math fanning out to a new node
        {"source": "GreeksProvider", "destination": "OptionChainGrid", "update_count": 1, "latency_ms": 1.0},
        {"source": "GreeksProvider", "destination": "OptionChainNotifier", "update_count": 1, "latency_ms": 1.0}
    ],
    "weights": {}
})

# Read history
history = []
with open(history_file, "r") as f:
    for line in f:
        if line.strip():
            history.append(json.loads(line))

# Predict
print("Predicting Guidance...")
pred_payload = {
    "history": history,
    "blast_radius": "core_math"
}

res = subprocess.run([
    "python3", "scripts/rpc_probe.py",
    "--method", "predict_guidance",
    "--params", json.dumps(pred_payload)
], capture_output=True, text=True)

print("Prediction:", res.stdout)
