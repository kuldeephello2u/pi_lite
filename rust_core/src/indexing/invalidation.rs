use std::path::Path;
use crate::graph::GraphEngine;

impl GraphEngine {
    pub fn invalidate_file(&mut self, file_path: &str) {
        let file_key = GraphEngine::canonical_file_key(Path::new(file_path));

        // 1. Remove owned nodes
        if let Some(symbols) = self.file_symbols.remove(&file_key) {
            for symbol_id in symbols {
                if let Some(node_idx) = self.index.remove(&symbol_id) {
                    // Petgraph's remove_node also removes all associated edges
                    self.graph.remove_node(node_idx);
                }
            }
        }

        // 2. Clear freshness state
        self.file_freshness.remove(&file_key);

        // 3. Trigger transitive invalidation (Placeholder for Impact Cache)
        self.invalidate_dependent_caches(&file_key);
    }

    fn invalidate_dependent_caches(&self, _file_key: &str) {
        // This will be used by the Impact Cache subsystem later
    }
}
