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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub blast_radius: Option<serde_json::Value>,
}

impl GraphEngine {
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
                    file_path: self.symbol_to_file.get(&dep).cloned(),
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

        let mut blast_radius = None;
        if let Some(file_path) = self.symbol_to_file.get(symbol_id) {
            let policy = crate::policy::PolicyEngine::new(&self.root);
            blast_radius = Some(policy.evaluate_blast_radius(file_path));
        }

        let result = ImpactResult {
            symbol_id: symbol_id.to_string(),
            risk_score,
            impacted_nodes,
            blast_radius,
        };

        self.impact_cache
            .insert(key, result.clone(), touched_symbols);

        self.telemetry.query.analyze_impact_total_ms += sw.elapsed_ms();
        result
    }

    pub fn analyze_file_impact_deterministic(
        &mut self,
        file_path: &str,
        max_depth: Option<u32>,
    ) -> serde_json::Value {
        let file_key = Self::canonical_file_key(std::path::Path::new(file_path));
        let symbol_ids = self
            .file_symbols
            .get(&file_key)
            .cloned()
            .unwrap_or_default();

        let depth = max_depth.unwrap_or(5);
        let mut all_impacted_nodes = std::collections::HashMap::new();
        let mut per_symbol_summary = std::collections::BTreeMap::new();
        let mut warnings = Vec::new();

        if symbol_ids.is_empty() {
            warnings.push(format!("No symbols were indexed or found in {}", file_path));
        }

        for sym_id in &symbol_ids {
            let res = self.analyze_impact_deterministic(sym_id, depth);
            if res.impacted_nodes.is_empty() {
                warnings.push(format!("Symbol '{}' could not be traced (0 downstream impact).", sym_id));
            }
            let impacted_count = res.impacted_nodes.len();
            for node in res.impacted_nodes {
                let key = (node.symbol.clone(), node.file_path.clone());
                all_impacted_nodes
                    .entry(key)
                    .and_modify(|existing: &mut ImpactNode| {
                        if node.distance < existing.distance {
                            existing.distance = node.distance;
                        }
                        if node.weight > existing.weight {
                            existing.weight = node.weight;
                        }
                    })
                    .or_insert(node);
            }
            per_symbol_summary.insert(
                sym_id.clone(),
                serde_json::json!({
                    "qualified_id": sym_id,
                    "impacted_count": impacted_count,
                    "risk_score": res.risk_score
                }),
            );
        }

        let mut union_impacted_nodes: Vec<ImpactNode> = all_impacted_nodes.into_values().collect();
        union_impacted_nodes.sort_by(|a, b| {
            a.distance
                .cmp(&b.distance)
                .then_with(|| a.symbol.cmp(&b.symbol))
                .then_with(|| a.file_path.cmp(&b.file_path))
        });

        let direct_count = union_impacted_nodes
            .iter()
            .filter(|node| node.distance == 1)
            .count() as f32;
        let transitive_count = union_impacted_nodes
            .iter()
            .filter(|node| node.distance > 1)
            .count() as f32;
        let aggregate_risk_score = ((direct_count * 0.15) + (transitive_count * 0.05)).min(1.0);

        let policy = crate::policy::PolicyEngine::new(&self.root);
        let blast_radius = policy.evaluate_blast_radius(file_path);

        serde_json::json!({
            "file": file_path,
            "file_key": file_key,
            "aggregate_risk_score": aggregate_risk_score,
            "impacted_nodes": union_impacted_nodes,
            "per_symbol_summary": per_symbol_summary,
            "symbols": symbol_ids,
            "warnings": warnings,
            "blast_radius": blast_radius
        })
    }
}

