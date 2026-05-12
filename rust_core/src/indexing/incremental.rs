use tree_sitter::Parser;
use walkdir::WalkDir;
use crate::graph::{GraphEngine, EdgeKind, EdgeMetadata};
use crate::indexing::parsers::AdapterManager;

impl GraphEngine {
    pub fn index_directory(&mut self, path: &str) -> Result<(), String> {
        let manager = AdapterManager::new();
        let mut parser = Parser::new();

        for entry in WalkDir::new(path).into_iter().filter_map(|e| e.ok()) {
            let p = entry.path();
            if p.is_file() {
                if let Some(adapter) = manager.get_adapter(p.to_str().unwrap_or("")) {
                    if let Ok(source) = std::fs::read_to_string(p) {
                        self.index_source(&source, p.to_str().unwrap_or(""), adapter, &mut parser)?;
                    }
                }
            }
        }
        Ok(())
    }

    pub fn index_source(&mut self, source: &str, file_path: &str, adapter: &dyn crate::indexing::parsers::LanguageAdapter, parser: &mut Parser) -> Result<(), String> {
        parser.set_language(&adapter.tree_sitter_language()).map_err(|e| e.to_string())?;
        let tree = parser.parse(source, None).ok_or("Failed to parse")?;
        
        let symbols = adapter.extract_symbols(&tree, source, file_path);
        let calls = adapter.extract_calls(&tree, source, file_path);

        for sym in symbols {
            let node_idx = self.get_or_create_node(&sym.id);
            // In a real implementation, we would update symbol metadata here
        }

        for call in calls {
            if let Some(callee_name) = call.callee.local_name {
                // Simplified call resolution: just link by name if unique (placeholder logic)
                let caller_idx = self.get_or_create_node(&call.caller);
                let callee_idx = self.get_or_create_node(&callee_name);
                self.graph.add_edge(caller_idx, callee_idx, EdgeMetadata::new(EdgeKind::Call, 1.0));
            }
        }

        Ok(())
    }
}
