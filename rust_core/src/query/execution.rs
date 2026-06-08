use crate::graph::{EdgeKind, GraphEngine, Stopwatch};
use petgraph::visit::EdgeRef;
use petgraph::Direction;
use std::collections::{HashSet, VecDeque};

impl GraphEngine {
    pub fn get_neighbors(
        &self,
        symbol_id: &str,
        kind: EdgeKind,
        direction: Direction,
    ) -> Vec<String> {
        let idx = match self.index.get(symbol_id) {
            Some(i) => *i,
            None => return Vec::new(),
        };

        self.graph
            .edges_directed(idx, direction)
            .filter(|e| e.weight().kind == kind)
            .filter_map(|e| {
                let neighbor_idx = match direction {
                    Direction::Outgoing => e.target(),
                    Direction::Incoming => e.source(),
                };
                self.resolve_node(neighbor_idx)
            })
            .collect()
    }

    pub fn get_trace_readonly(
        &self,
        symbol_id: String,
        budget: &crate::query::query_budget::QueryBudget,
    ) -> Vec<String> {
        let sw = Stopwatch::start();
        let mut trace = Vec::new();
        let mut queue = VecDeque::new();
        queue.push_back((symbol_id, 0));
        let mut visited = HashSet::new();
        let mut expansions = 0;

        while let Some((curr, depth)) = queue.pop_front() {
            if sw.elapsed_ms() as u64 > budget.timeout_ms {
                break;
            }
            if trace.len() >= budget.max_nodes as usize || expansions >= budget.max_expansions {
                break;
            }
            if depth >= budget.max_depth || !visited.insert(curr.clone()) {
                continue;
            }
            trace.push(curr.clone());
            expansions += 1;
            let neighbors = self.get_neighbors(&curr, EdgeKind::Call, Direction::Outgoing);
            for n in neighbors {
                queue.push_back((n, depth + 1));
            }
        }

        trace
    }

    pub fn get_trace(
        &mut self,
        symbol_id: String,
        budget: &crate::query::query_budget::QueryBudget,
    ) -> Vec<String> {
        let sw = Stopwatch::start();
        self.telemetry.query.trace_dependencies_calls += 1;
        let trace = self.get_trace_readonly(symbol_id, budget);
        self.telemetry.query.trace_dependencies_total_ms += sw.elapsed_ms();
        trace
    }

    pub fn get_dependents(&self, symbol_id: &str) -> Vec<String> {
        self.get_neighbors(symbol_id, EdgeKind::Call, Direction::Incoming)
    }

    pub fn trace_file_dependencies_readonly(
        &self,
        file_path: &str,
        max_depth: Option<u32>,
    ) -> serde_json::Value {
        let file_key = Self::canonical_file_key(std::path::Path::new(file_path));
        let symbol_ids = self
            .file_symbols
            .get(&file_key)
            .cloned()
            .unwrap_or_default();

        let depth = max_depth.unwrap_or(3);
        let mut budget = crate::query::query_budget::QueryBudget::default();
        budget.max_depth = depth;

        let mut per_symbol_dependency_traces = std::collections::BTreeMap::new();
        let mut union_dependencies = std::collections::BTreeSet::new();
        let mut warnings = Vec::new();

        if symbol_ids.is_empty() {
            warnings.push(format!("No symbols were indexed or found in {}", file_path));
        }

        for sym_id in &symbol_ids {
            let trace = self.get_trace_readonly(sym_id.clone(), &budget);
            if trace.is_empty() {
                warnings.push(format!("Symbol '{}' could not be traced (0 dependencies).", sym_id));
            }
            let mut sorted_trace = trace.clone();
            sorted_trace.sort();
            for dep in &trace {
                union_dependencies.insert(dep.clone());
            }
            per_symbol_dependency_traces.insert(sym_id.clone(), sorted_trace);
        }

        let union_list: Vec<String> = union_dependencies.into_iter().collect();

        serde_json::json!({
            "file": file_path,
            "file_key": file_key,
            "symbols_analyzed": symbol_ids,
            "per_symbol_dependency_traces": per_symbol_dependency_traces,
            "union_dependencies": union_list,
            "warnings": warnings
        })
    }
}

