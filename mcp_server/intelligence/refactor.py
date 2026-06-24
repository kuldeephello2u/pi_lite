from typing import List, Dict, Optional, Any

def generate_refactor_plan(
    boundary_violation: Optional[str],
    max_fanout_growth: int,
    expanding_node: str,
    max_edge_growth: int,
    worst_edge: str,
    expected_breach_commits: Optional[int],
    blast_radius: str
) -> Optional[Dict[str, Any]]:
    actions = []
    affected_nodes = []
    root_cause = ""
    risk_level = "low"

    if boundary_violation:
        parts = worst_edge.split("->")
        if len(parts) == 2:
            actions.append({"action": "DecoupleLayerBoundary", "source": parts[0].strip(), "dest": parts[1].strip()})
            affected_nodes.extend([parts[0].strip(), parts[1].strip()])
        root_cause = boundary_violation
        risk_level = "high"
    elif max_fanout_growth > 0:
        actions.append({"action": "ReduceFanout", "source": expanding_node})
        actions.append({"action": "IntroduceMemoization", "target": expanding_node})
        affected_nodes.append(expanding_node)
        root_cause = f"{expanding_node} fanout expansion"
        risk_level = "medium"
    elif max_edge_growth > 20:
        parts = worst_edge.split("->")
        if len(parts) == 2:
            actions.append({"action": "ThrottleUpdateChain", "source": parts[0].strip(), "dest": parts[1].strip()})
            affected_nodes.extend([parts[0].strip(), parts[1].strip()])
        root_cause = f"Surging edge weight on {worst_edge}"
        risk_level = "medium"

    if not actions and expected_breach_commits is None:
        return None

    if expected_breach_commits is not None and expected_breach_commits <= 3:
        parts = worst_edge.split("->")
        if len(parts) == 2:
            actions.append({"action": "SplitProvider", "target": parts[1].strip()})
            if not root_cause:
                root_cause = f"Performance breach imminent due to {parts[1].strip()}"
        risk_level = "high"

    if not actions:
        return None

    causal_chain = [part.strip() for part in worst_edge.split("->")] if worst_edge else [expanding_node]

    return {
        "root_cause": root_cause,
        "affected_nodes": affected_nodes,
        "suggested_actions": actions,
        "expected_improvement": 35.0,
        "risk_level": risk_level,
        "causal_chain": causal_chain,
        "blast_radius_domain": blast_radius,
        "requires_human_approval": True
    }
