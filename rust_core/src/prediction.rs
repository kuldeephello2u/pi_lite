use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SemanticNodeMetrics {
    pub category: String,
    pub blast_radius: String,
    pub fanout: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SemanticEdgeMetrics {
    pub updates: u32,
    pub latency_ms: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SemanticGraphSnapshot {
    pub commit: String,
    pub timestamp: u64,
    pub replay_fps: f64,
    #[serde(default)]
    pub nodes: HashMap<String, SemanticNodeMetrics>,
    #[serde(default)]
    pub edges: HashMap<String, SemanticEdgeMetrics>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PredictionPayload {
    pub history: Vec<SemanticGraphSnapshot>,
    pub blast_radius: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GuidanceReport {
    pub correctness_stable: bool,
    pub performance_trend: String,
    pub topology_trend: String,
    pub expected_breach_commits: Option<usize>,
    pub root_cause_candidate: Option<String>,
    pub edge_growth: Option<String>,
    pub governance_alert: String,
    pub recommendation: String,
    pub refactor_plan: Option<crate::refactor::refactor_engine::RefactorPlan>,
    pub confidence: f32,
}

pub fn calculate_linear_regression(y_values: &[f64]) -> (f64, f64) {
    let n = y_values.len() as f64;
    if n < 2.0 {
        return (0.0, y_values.last().copied().unwrap_or(0.0));
    }

    let mut sum_x = 0.0;
    let mut sum_y = 0.0;
    let mut sum_xy = 0.0;
    let mut sum_xx = 0.0;

    for (i, &y) in y_values.iter().enumerate() {
        let x = i as f64;
        sum_x += x;
        sum_y += y;
        sum_xy += x * y;
        sum_xx += x * x;
    }

    let slope = (n * sum_xy - sum_x * sum_y) / (n * sum_xx - sum_x * sum_x);
    let intercept = (sum_y - slope * sum_x) / n;

    (slope, intercept)
}

pub fn predict_guidance(payload: &PredictionPayload, rt: &crate::graph::runtime_topology::RuntimeTopology) -> GuidanceReport {
    let history = &payload.history;
    let mut fps_values: Vec<f64> = history.iter().map(|h| h.replay_fps).collect();
    
    // Performance Trend
    let mut performance_trend = "Stable".to_string();
    let mut expected_breach_commits: Option<usize> = None;
    let current_fps = fps_values.last().copied().unwrap_or(60.0);

    if fps_values.len() >= 2 {
        let (slope, _) = calculate_linear_regression(&fps_values);
        if slope < -0.5 {
            let pct_decline = (slope.abs() / current_fps) * 100.0;
            performance_trend = format!("Replay FPS declining {:.1}% per commit", pct_decline);
            
            // Predict breach of 40 FPS budget
            if current_fps > 40.0 {
                let commits = ((40.0 - current_fps) / slope).abs().ceil() as usize;
                expected_breach_commits = Some(commits);
            } else {
                expected_breach_commits = Some(0); // Already breached
            }
        } else if slope > 0.5 {
            performance_trend = format!("Replay FPS improving by {:.1} per commit", slope);
        }
    }

    // Semantic Boundary Violations & Edge Growth
    let mut root_cause_candidate = None;
    let mut edge_growth = None;
    let mut topology_trend = "Stable".to_string();
    
    let mut boundary_violation = None;
    let mut max_fanout_growth = 0;
    let mut expanding_node = String::new();
    let mut max_edge_growth = 0;
    let mut worst_edge = String::new();

    if history.len() >= 2 {
        let last = &history[history.len() - 1];
        let prev = &history[history.len() - 2];

        for (edge_id, current_edge) in &last.edges {
            let current_weight = current_edge.updates;
            let mut prev_weight = 0;
            
            if let Some(prev_edge) = prev.edges.get(edge_id) {
                prev_weight = prev_edge.updates;
            } else if current_weight > 0 {
                // New edge appeared
                // Check if it's a boundary violation (e.g., Data Ingestion -> Presentation)
                let parts: Vec<&str> = edge_id.split("->").collect();
                if parts.len() == 2 {
                    let s_id = parts[0];
                    let d_id = parts[1];
                    let s_cat = last.nodes.get(s_id).map(|n| n.category.as_str()).unwrap_or("Unknown");
                    let d_cat = last.nodes.get(d_id).map(|n| n.category.as_str()).unwrap_or("Unknown");
                    
                    if s_cat == "Data Ingestion" && d_cat == "Presentation" {
                        boundary_violation = Some(format!("Boundary Violation: {} ({}) -> {} ({})", s_id, s_cat, d_id, d_cat));
                    }
                }
            }

            if current_weight > prev_weight {
                let growth = current_weight - prev_weight;
                if growth > max_edge_growth {
                    max_edge_growth = growth;
                    worst_edge = edge_id.clone();
                }
            }
        }

        if let Some(ref violation) = boundary_violation {
            topology_trend = violation.clone();
        } else if max_edge_growth > 0 {
            // Find the full propagation chain if possible
            let parts: Vec<&str> = worst_edge.split("->").collect();
            if parts.len() == 2 {
                let s_id = parts[0];
                let d_id = parts[1];
                
                let s_cat = last.nodes.get(s_id).map(|n| n.category.as_str()).unwrap_or("Unknown");
                let d_cat = last.nodes.get(d_id).map(|n| n.category.as_str()).unwrap_or("Unknown");
                    
                let formatted_chain = format!("{} ({})\n    → {} ({})", s_id, s_cat, d_id, d_cat);
                root_cause_candidate = Some(formatted_chain);
                edge_growth = Some(format!("+{} updates", max_edge_growth));
            }
        }
        
        // Blast Radius Expansion (fanout growth on high blast radius nodes)
        max_fanout_growth = 0;
        expanding_node = String::new();
        for (node_id, current_node) in &last.nodes {
            if current_node.blast_radius == "core_math" || current_node.blast_radius == "production" {
                if let Some(prev_node) = prev.nodes.get(node_id) {
                    if current_node.fanout > prev_node.fanout {
                        let growth = current_node.fanout - prev_node.fanout;
                        if growth > max_fanout_growth {
                            max_fanout_growth = growth;
                            expanding_node = format!("{} ({})", node_id, current_node.blast_radius);
                        }
                    }
                }
            }
        }
        
        if max_fanout_growth > 0 {
            if topology_trend == "Stable" {
                topology_trend = format!("Blast Radius Expansion: {} fanout increased by +{}", expanding_node, max_fanout_growth);
            }
        }
    }

    // Governance & Recommendation
    let governance_alert = match payload.blast_radius.as_str() {
        "core_math" => "High blast-radius subsystem modified (core_math)".to_string(),
        "production" => "Production subsystem modified".to_string(),
        "test_only" => "Test-only modification".to_string(),
        "tooling" => "Tooling modification".to_string(),
        _ => format!("Blast-radius subsystem modified ({})", payload.blast_radius),
    };

    let mut recommendation = "PROCEED".to_string();
    let mut confidence = 0.95;

    if payload.blast_radius == "core_math" {
        recommendation = "MANUAL REVIEW REQUIRED".to_string();
        confidence -= 0.05;
    }

    if expected_breach_commits.is_some() && expected_breach_commits.unwrap() <= 3 {
        recommendation = "BLOCK OR REVERT: Imminent Performance Breach".to_string();
        confidence -= 0.1;
    }

    // Refactoring Rules Engine
    let refactor_plan = crate::refactor::refactor_engine::generate_refactor_plan(
        boundary_violation,
        max_fanout_growth,
        expanding_node,
        max_edge_growth,
        worst_edge,
        expected_breach_commits,
        payload.blast_radius.clone(),
    );

    GuidanceReport {
        correctness_stable: true, // For now, assume true if tests passed to get here
        performance_trend,
        topology_trend,
        expected_breach_commits,
        root_cause_candidate,
        edge_growth,
        governance_alert,
        recommendation,
        refactor_plan,
        confidence,
    }
}
