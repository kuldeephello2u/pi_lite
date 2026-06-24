from typing import List, Dict, Optional, Any
from .refactor import generate_refactor_plan

def calculate_linear_regression(y_values: List[float]) -> tuple[float, float]:
    n = len(y_values)
    if n < 2:
        return (0.0, y_values[-1] if y_values else 0.0)

    sum_x = sum(range(n))
    sum_y = sum(y_values)
    sum_xy = sum(i * y for i, y in enumerate(y_values))
    sum_xx = sum(i * i for i in range(n))

    denominator = (n * sum_xx - sum_x * sum_x)
    if denominator == 0:
        return (0.0, sum_y / n)

    slope = (n * sum_xy - sum_x * sum_y) / denominator
    intercept = (sum_y - slope * sum_x) / n

    return slope, intercept

def predict_guidance(payload: Dict[str, Any], rt: Any = None) -> Dict[str, Any]:
    history = payload.get("history", [])
    blast_radius = payload.get("blast_radius", "unknown")
    
    fps_values = [h.get("replay_fps", 60.0) for h in history]
    
    performance_trend = "Stable"
    expected_breach_commits = None
    current_fps = fps_values[-1] if fps_values else 60.0

    if len(fps_values) >= 2:
        slope, _ = calculate_linear_regression(fps_values)
        if slope < -0.5:
            pct_decline = (abs(slope) / current_fps) * 100.0 if current_fps > 0 else 100.0
            performance_trend = f"Replay FPS declining {pct_decline:.1f}% per commit"
            
            if current_fps > 40.0:
                commits = int(abs((40.0 - current_fps) / slope)) + 1
                expected_breach_commits = commits
            else:
                expected_breach_commits = 0
        elif slope > 0.5:
            performance_trend = f"Replay FPS improving by {slope:.1f} per commit"

    root_cause_candidate = None
    edge_growth = None
    topology_trend = "Stable"
    
    boundary_violation = None
    max_fanout_growth = 0
    expanding_node = ""
    max_edge_growth = 0
    worst_edge = ""

    if len(history) >= 2:
        last = history[-1]
        prev = history[-2]
        last_edges = last.get("edges", {})
        prev_edges = prev.get("edges", {})
        last_nodes = last.get("nodes", {})
        prev_nodes = prev.get("nodes", {})

        for edge_id, current_edge in last_edges.items():
            current_weight = current_edge.get("updates", 0)
            prev_weight = prev_edges.get(edge_id, {}).get("updates", 0)
            
            if current_weight > 0 and prev_weight == 0:
                parts = edge_id.split("->")
                if len(parts) == 2:
                    s_id = parts[0].strip()
                    d_id = parts[1].strip()
                    s_cat = last_nodes.get(s_id, {}).get("category", "Unknown")
                    d_cat = last_nodes.get(d_id, {}).get("category", "Unknown")
                    
                    if s_cat == "Data Ingestion" and d_cat == "Presentation":
                        boundary_violation = f"Boundary Violation: {s_id} ({s_cat}) -> {d_id} ({d_cat})"

            if current_weight > prev_weight:
                growth = current_weight - prev_weight
                if growth > max_edge_growth:
                    max_edge_growth = growth
                    worst_edge = edge_id

        if boundary_violation:
            topology_trend = boundary_violation
        elif max_edge_growth > 0:
            parts = worst_edge.split("->")
            if len(parts) == 2:
                s_id = parts[0].strip()
                d_id = parts[1].strip()
                s_cat = last_nodes.get(s_id, {}).get("category", "Unknown")
                d_cat = last_nodes.get(d_id, {}).get("category", "Unknown")
                root_cause_candidate = f"{s_id} ({s_cat})\n    → {d_id} ({d_cat})"
                edge_growth = f"+{max_edge_growth} updates"

        for node_id, current_node in last_nodes.items():
            br = current_node.get("blast_radius", "")
            if br in ["core_math", "production"]:
                prev_node = prev_nodes.get(node_id)
                if prev_node:
                    c_fanout = current_node.get("fanout", 0)
                    p_fanout = prev_node.get("fanout", 0)
                    if c_fanout > p_fanout:
                        growth = c_fanout - p_fanout
                        if growth > max_fanout_growth:
                            max_fanout_growth = growth
                            expanding_node = f"{node_id} ({br})"
        
        if max_fanout_growth > 0 and topology_trend == "Stable":
            topology_trend = f"Blast Radius Expansion: {expanding_node} fanout increased by +{max_fanout_growth}"

    if blast_radius == "core_math":
        governance_alert = "High blast-radius subsystem modified (core_math)"
    elif blast_radius == "production":
        governance_alert = "Production subsystem modified"
    elif blast_radius == "test_only":
        governance_alert = "Test-only modification"
    elif blast_radius == "tooling":
        governance_alert = "Tooling modification"
    else:
        governance_alert = f"Blast-radius subsystem modified ({blast_radius})"

    recommendation = "PROCEED"
    confidence = 0.95

    if blast_radius == "core_math":
        recommendation = "MANUAL REVIEW REQUIRED"
        confidence -= 0.05

    if expected_breach_commits is not None and expected_breach_commits <= 3:
        recommendation = "BLOCK OR REVERT: Imminent Performance Breach"
        confidence -= 0.1

    refactor_plan = generate_refactor_plan(
        boundary_violation,
        max_fanout_growth,
        expanding_node,
        max_edge_growth,
        worst_edge,
        expected_breach_commits,
        blast_radius
    )

    return {
        "correctness_stable": True,
        "performance_trend": performance_trend,
        "topology_trend": topology_trend,
        "expected_breach_commits": expected_breach_commits,
        "root_cause_candidate": root_cause_candidate,
        "edge_growth": edge_growth,
        "governance_alert": governance_alert,
        "recommendation": recommendation,
        "refactor_plan": refactor_plan,
        "confidence": confidence
    }
