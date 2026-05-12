use std::collections::{HashSet, VecDeque};
use petgraph::visit::EdgeRef;
use petgraph::Direction;
use crate::graph::{GraphEngine, EdgeKind};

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
                self.graph.node_weight(neighbor_idx).cloned()
            })
            .collect()
    }

    pub fn get_trace(&self, symbol_id: String, max_depth: u32) -> Vec<String> {
        let mut trace = Vec::new();
        let mut queue = VecDeque::new();
        queue.push_back((symbol_id, 0));
        let mut visited = HashSet::new();

        while let Some((curr, depth)) = queue.pop_front() {
            if depth >= max_depth || !visited.insert(curr.clone()) {
                continue;
            }
            trace.push(curr.clone());
            let neighbors = self.get_neighbors(&curr, EdgeKind::Call, Direction::Outgoing);
            for n in neighbors {
                queue.push_back((n, depth + 1));
            }
        }
        trace
    }

    pub fn get_dependents(&self, symbol_id: &str) -> Vec<String> {
        self.get_neighbors(symbol_id, EdgeKind::Call, Direction::Incoming)
    }
}
