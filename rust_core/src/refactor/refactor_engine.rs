use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum RefactorAction {
    SplitProvider { target: String },
    IntroduceMemoization { target: String },
    IsolateSelector { target: String },
    AddCachingLayer { target: String },
    ReduceFanout { source: String },
    DecoupleLayerBoundary { source: String, dest: String },
    ThrottleUpdateChain { source: String, dest: String },
    EnforceBoundaryIsolation { from: String, to: String },
    ExtractSubgraph { nodes: Vec<String> },
    InvertDependency { source: String, target: String },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RefactorPlan {
    pub root_cause: String,
    pub affected_nodes: Vec<String>,
    pub suggested_actions: Vec<RefactorAction>,
    pub expected_improvement: f64,
    pub risk_level: String,
    pub causal_chain: Vec<String>,
    pub blast_radius_domain: Option<String>,
    pub requires_human_approval: bool,
}

pub fn generate_refactor_plan(
    boundary_violation: Option<String>,
    max_fanout_growth: u32,
    expanding_node: String,
    max_edge_growth: u32,
    worst_edge: String,
    expected_breach_commits: Option<usize>,
    blast_radius: String,
) -> Option<RefactorPlan> {
    let mut actions = Vec::new();
    let mut affected_nodes = Vec::new();
    let mut root_cause = String::new();
    let mut risk_level = "low".to_string();

    if let Some(violation) = &boundary_violation {
        // violation string is formatted like "Boundary Violation: s_id (s_cat) -> d_id (d_cat)"
        // We can just use the worst_edge as a proxy for the source/dest
        let parts: Vec<&str> = worst_edge.split("->").collect();
        if parts.len() == 2 {
            actions.push(RefactorAction::DecoupleLayerBoundary {
                source: parts[0].to_string(),
                dest: parts[1].to_string(),
            });
            affected_nodes.push(parts[0].to_string());
            affected_nodes.push(parts[1].to_string());
        }
        root_cause = violation.clone();
        risk_level = "high".to_string();
    } else if max_fanout_growth > 0 {
        actions.push(RefactorAction::ReduceFanout {
            source: expanding_node.clone(),
        });
        actions.push(RefactorAction::IntroduceMemoization {
            target: expanding_node.clone(),
        });
        affected_nodes.push(expanding_node.clone());
        root_cause = format!("{} fanout expansion", expanding_node);
        risk_level = "medium".to_string();
    } else if max_edge_growth > 20 {
        let parts: Vec<&str> = worst_edge.split("->").collect();
        if parts.len() == 2 {
            actions.push(RefactorAction::ThrottleUpdateChain {
                source: parts[0].to_string(),
                dest: parts[1].to_string(),
            });
            affected_nodes.push(parts[0].to_string());
            affected_nodes.push(parts[1].to_string());
        }
        root_cause = format!("Surging edge weight on {}", worst_edge);
        risk_level = "medium".to_string();
    }

    // Only generate RefactorPlan on real detected pathology
    if actions.is_empty() && expected_breach_commits.is_none() {
        return None;
    }

    if let Some(commits) = expected_breach_commits {
        if commits <= 3 {
            // Find worst edge dest to split
            let parts: Vec<&str> = worst_edge.split("->").collect();
            if parts.len() == 2 {
                actions.push(RefactorAction::SplitProvider {
                    target: parts[1].to_string(),
                });
                if root_cause.is_empty() {
                    root_cause = format!("Performance breach imminent due to {}", parts[1]);
                }
            }
            risk_level = "high".to_string();
        }
    }

    if actions.is_empty() {
        return None;
    }

    let causal_chain = if !worst_edge.is_empty() {
        worst_edge.split("->").map(|s| s.to_string()).collect()
    } else {
        vec![expanding_node.clone()]
    };

    Some(RefactorPlan {
        root_cause,
        affected_nodes,
        suggested_actions: actions,
        expected_improvement: 35.0, // Default optimistic heuristic
        risk_level,
        causal_chain,
        blast_radius_domain: Some(blast_radius),
        requires_human_approval: true,
    })
}
