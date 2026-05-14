use serde::{Deserialize, Serialize};
use crate::graph::{GraphEngine, ImpactCacheKey, Stopwatch, EdgeKind};
use petgraph::Direction;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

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

        let mut queue: VecDeque<(String, u32)> = VecDeque::new();
        let mut visited: BTreeSet<String> = BTreeSet::new();
        let mut impacted_by_symbol: BTreeMap<String, ImpactNode> = BTreeMap::new();
        let mut touched_symbols: Vec<String> = vec![symbol_id.to_string()];
        let mut expansions = 0usize;

        visited.insert(symbol_id.to_string());
        queue.push_back((symbol_id.to_string(), 0));

        while let Some((current, distance)) = queue.pop_front() {
            if sw.elapsed_ms() as u64 > key.timeout_ms || expansions >= key.max_expansions as usize {
                break;
            }
            if distance >= max_depth || impacted_by_symbol.len() >= key.max_nodes as usize {
                continue;
            }

            let mut dependents = self.get_neighbors(&current, EdgeKind::Call, Direction::Incoming);
            dependents.sort();
            dependents.dedup();

            for dep in dependents {
                if !visited.insert(dep.clone()) {
                    continue;
                }

                let dep_distance = distance + 1;
                let weight = 1.0 / dep_distance as f32;
                touched_symbols.push(dep.clone());
                impacted_by_symbol.insert(dep.clone(), ImpactNode {
                    symbol: dep.clone(),
                    file_path: None,
                    distance: dep_distance,
                    weight,
                });
                queue.push_back((dep, dep_distance));

                if impacted_by_symbol.len() >= key.max_nodes as usize {
                    break;
                }
            }

            expansions += 1;
        }

        touched_symbols.sort();
        touched_symbols.dedup();

        let impacted_nodes: Vec<ImpactNode> = impacted_by_symbol.into_values().collect();
        let risk_score = impacted_nodes
            .iter()
            .map(|node| 0.1 * node.weight)
            .sum::<f32>()
            .min(1.0);

        let result = ImpactResult {
            symbol_id: symbol_id.to_string(),
            risk_score,
            impacted_nodes,
        };

        self.impact_cache.insert(key, result.clone(), touched_symbols);

        self.telemetry.query.analyze_impact_total_ms += sw.elapsed_ms();
        result
    }
}
