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
            if p.is_file() && GraphEngine::should_index(p) {
                if let Some(adapter) = manager.get_adapter(p.to_str().unwrap_or("")) {
                    if let Ok(source) = std::fs::read_to_string(p) {
                        self.index_source(&source, p.to_str().unwrap_or(""), adapter, &mut parser)?;
                    }
                }
            }
        }
        Ok(())
    }

    pub fn remove_file_nodes(&mut self, file_path: &str) {
        if let Some(nodes) = self.file_symbols.remove(file_path) {
            for idx in nodes {
                if let Some(weight_id) = self.graph.node_weight(idx) {
                    let w_id = *weight_id;
                    if let Some(symbol_id) = self.id_map.get(w_id as usize) {
                        self.reverse_index.remove(symbol_id);
                    }
                    self.index.remove(&w_id);
                }
                self.graph.remove_node(idx);
            }
        }
    }

    pub fn index_file(&mut self, file_path: &str) -> Result<(), String> {
        let manager = AdapterManager::new();
        let mut parser = Parser::new();
        
        if let Some(adapter) = manager.get_adapter(file_path) {
            if let Ok(source) = std::fs::read_to_string(file_path) {
                // Remove old state first
                self.remove_file_nodes(file_path);
                self.index_source(&source, file_path, adapter, &mut parser)?;
            }
        }
        Ok(())
    }

    pub fn index_source(&mut self, source: &str, file_path: &str, adapter: &dyn crate::indexing::parsers::LanguageAdapter, parser: &mut Parser) -> Result<(), String> {
        parser.set_language(&adapter.tree_sitter_language()).map_err(|e| e.to_string())?;
        let tree = parser.parse(source, None).ok_or("Failed to parse")?;
        
        let symbols = adapter.extract_symbols(&tree, source, file_path);
        let calls = adapter.extract_calls(&tree, source, file_path);

        let mut file_nodes = Vec::new();
        for sym in symbols {
            let node_idx = self.get_or_create_node(&sym.id);
            file_nodes.push(node_idx);
        }
        self.file_symbols.insert(file_path.to_string(), file_nodes);

        for call in calls {
            if let Some(callee_name) = call.callee.local_name {
                let caller_idx = self.get_or_create_node(&call.caller);
                let callee_idx = self.get_or_create_node(&callee_name);
                self.graph.add_edge(caller_idx, callee_idx, EdgeMetadata::new(EdgeKind::Call, 1.0));
            }
        }

        Ok(())
    }
}
