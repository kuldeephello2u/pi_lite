use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet, VecDeque};

use crate::graph::{GraphEngine, ImpactCacheKey, Stopwatch};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ImpactNode {
    pub symbol: String,
    pub file_path: Option<String>,
    pub distance: u32,
    pub weight: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ImpactResult {
    pub symbol_id: String,
    pub risk_score: f32,
    pub impacted_nodes: Vec<ImpactNode>,
}

impl GraphEngine {
    fn symbol_file_lookup(&self) -> HashMap<String, String> {
        let mut pairs = Vec::new();
        for (file, symbols) in &self.file_symbols {
            for symbol in symbols {
                pairs.push((symbol.clone(), file.clone()));
            }
        }
        pairs.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));

        let mut lookup = HashMap::new();
        for (symbol, file) in pairs {
            lookup.entry(symbol).or_insert(file);
        }
        lookup
    }

    pub fn analyze_impact_deterministic(
        &mut self,
        symbol_id: &str,
        max_depth: u32,
    ) -> ImpactResult {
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

        let file_lookup = self.symbol_file_lookup();
        let mut impacted_nodes = Vec::new();
        let mut touched_symbols = vec![symbol_id.to_string()];
        let mut visited = HashSet::new();
        let mut queue = VecDeque::new();
        let mut expansions = 0usize;

        visited.insert(symbol_id.to_string());
        queue.push_back((symbol_id.to_string(), 0u32));

        while let Some((current, distance)) = queue.pop_front() {
            if distance >= max_depth || expansions >= 1000 {
                continue;
            }
            expansions += 1;

            let mut dependents = self.get_dependents(&current);
            dependents.sort();

            for dep in dependents {
                if !visited.insert(dep.clone()) {
                    continue;
                }

                let next_distance = distance + 1;
                touched_symbols.push(dep.clone());
                impacted_nodes.push(ImpactNode {
                    symbol: dep.clone(),
                    file_path: file_lookup.get(&dep).cloned(),
                    distance: next_distance,
                    weight: 1.0 / next_distance as f32,
                });
                queue.push_back((dep, next_distance));

                if impacted_nodes.len() >= 1000 {
                    break;
                }
            }
        }

        impacted_nodes.sort_by(|a, b| {
            a.distance
                .cmp(&b.distance)
                .then_with(|| a.symbol.cmp(&b.symbol))
                .then_with(|| a.file_path.cmp(&b.file_path))
        });
        touched_symbols.sort();
        touched_symbols.dedup();

        let direct = impacted_nodes
            .iter()
            .filter(|node| node.distance == 1)
            .count() as f32;
        let transitive = impacted_nodes
            .iter()
            .filter(|node| node.distance > 1)
            .count() as f32;
        let risk_score = ((direct * 0.15) + (transitive * 0.05)).min(1.0);

        let result = ImpactResult {
            symbol_id: symbol_id.to_string(),
            risk_score,
            impacted_nodes,
        };

        self.impact_cache
            .insert(key, result.clone(), touched_symbols);

        self.telemetry.query.analyze_impact_total_ms += sw.elapsed_ms();
        result
    }
}
