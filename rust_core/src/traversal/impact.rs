use serde::{Deserialize, Serialize};
use crate::graph::{GraphEngine, ImpactCacheKey, Stopwatch};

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
    pub fn analyze_impact_deterministic(&mut self, symbol_id: &str, max_depth: u32) -> ImpactResult {
        let sw = Stopwatch::start();
        self.telemetry.query.analyze_impact_calls += 1;

        let key = ImpactCacheKey {
            symbol: symbol_id.to_string(),
            graph_version: self.graph_version,
            max_depth,
            max_nodes: 1000,
            max_expansions: 1000,
            timeout_ms: 100,
        };

        if let Some(cached) = self.impact_cache.get(&key) {
            self.telemetry.query.analyze_impact_total_ms += sw.elapsed_ms();
            return cached;
        }

        let mut impacted_nodes = Vec::new();
        let dependents = self.get_dependents(symbol_id);
        
        let mut touched_symbols = vec![symbol_id.to_string()];
        
        for dep in dependents {
            touched_symbols.push(dep.clone());
            impacted_nodes.push(ImpactNode {
                symbol: dep,
                file_path: None, // Placeholder
                distance: 1,
                weight: 1.0,
            });
        }

        let result = ImpactResult {
            symbol_id: symbol_id.to_string(),
            risk_score: (impacted_nodes.len() as f32 * 0.1).min(1.0),
            impacted_nodes,
        };

        self.impact_cache.insert(key, result.clone(), touched_symbols);

        self.telemetry.query.analyze_impact_total_ms += sw.elapsed_ms();
        result
    }
}
