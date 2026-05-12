use serde::{Deserialize, Serialize};
use crate::graph::GraphEngine;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImpactNode {
    pub symbol: String,
    pub file_path: Option<String>,
    pub distance: u32,
    pub weight: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImpactResult {
    pub symbol_id: String,
    pub risk_score: f32,
    pub impacted_nodes: Vec<ImpactNode>,
}

impl GraphEngine {
    pub fn analyze_impact_deterministic(&self, symbol_id: &str, _max_depth: u32) -> ImpactResult {
        let mut impacted_nodes = Vec::new();
        let dependents = self.get_dependents(symbol_id);
        
        for dep in dependents {
            impacted_nodes.push(ImpactNode {
                symbol: dep,
                file_path: None, // Placeholder
                distance: 1,
                weight: 1.0,
            });
        }

        ImpactResult {
            symbol_id: symbol_id.to_string(),
            risk_score: (impacted_nodes.len() as f32 * 0.1).min(1.0),
            impacted_nodes,
        }
    }
}
