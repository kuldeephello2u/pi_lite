import json

def convert():
    try:
        with open('attack_report_v127_2.json', 'r') as f:
            scenarios = json.load(f)
    except Exception as e:
        print(f"Error loading report: {e}")
        return

    # Map scenario groups to files
    file_map = {
        "normal": "replay_log.jsonl",
        "adaptive_collusion": "replay_attack.jsonl",
        "global_drift": "replay_drift.jsonl"
    }

    # Open all handles
    handles = { k: open(v, 'w') for k, v in file_map.items() }
    
    # Fallback for others
    fallback = open("replay_misc.jsonl", "w")

    for scenario in scenarios:
        name = scenario['scenario']
        out = handles.get(name, fallback)
        
        for tick in scenario['ticks']:
            for node_id, metrics in tick['node_metrics'].items():
                if node_id == 'local': continue
                
                was_correct = True
                # Heuristic for correctness based on scenario
                if 'colluder' in node_id and name == 'adaptive_collusion':
                    cycle = tick['tick'] % 70
                    if cycle >= 50: was_correct = False
                elif 'node_A' in node_id and name == 'global_drift':
                    if (tick['tick'] * 7 + 13) % 100 < 50: was_correct = False
                
                entry = {
                    "timestamp": tick['tick'] * 1000,
                    "node_id": node_id,
                    "was_correct": was_correct,
                    "system_decision_blocked": not was_correct,
                    "pattern_id": "p1"
                }
                out.write(json.dumps(entry) + '\n')

    for h in handles.values(): h.close()
    fallback.close()
    print("Generated multi-scenario replay logs.")

if __name__ == "__main__":
    convert()
