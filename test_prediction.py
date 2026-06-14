import json
import subprocess
from time import perf_counter

history_file = "/home/kuldeep/Desktop/code/option-chain-app/frontend/test/goldens/performance/trend_history.jsonl"
history = []
with open(history_file, 'r') as f:
    for line in f:
        line = line.strip()
        if line:
            entry = json.loads(line)
            # Add dummy edges to history entry if it doesn't have them
            if 'edges' not in entry:
                entry['edges'] = {
                    "OptionChainNotifier->GreeksProvider": entry['provider_fanout'] // 2,
                    "GreeksProvider->StrategySignalsProvider": entry['provider_fanout'] // 3
                }
            history.append(entry)

# Inject an intentional jump at the last commit to test supernode/root-cause
if len(history) > 0:
    history[-1]['edges']['OptionChainNotifier->GreeksProvider'] += 10
    history[-1]['edges']['GreeksProvider->StrategySignalsProvider'] += 20

payload = {
    "history": history,
    "blast_radius": "core_math"
}

res = subprocess.run([
    "python3", "scripts/rpc_probe.py", 
    "--method", "predict_guidance", 
    "--params", json.dumps(payload)
], capture_output=True, text=True)

print(res.stdout)
