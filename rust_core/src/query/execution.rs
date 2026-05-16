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
}
