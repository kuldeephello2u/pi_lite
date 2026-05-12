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
        // Convert file_path to module prefix to find associated nodes
        let module_base = file_path.replace("/", "::").replace(".rs", "").replace(".py", "").replace(".js", "").replace(".ts", "").replace(".go", "");
        let module_prefix = if module_base.starts_with("::") {
            module_base[2..].to_string()
        } else {
            module_base.clone()
        };

        let nodes_to_remove: Vec<_> = self.graph.node_indices()
            .filter(|&idx| {
                if let Some(weight) = self.graph.node_weight(idx) {
                    weight.contains(&module_prefix)
                } else {
                    false
                }
            })
            .collect();

        for idx in nodes_to_remove {
            if let Some(weight) = self.graph.node_weight(idx) {
                self.index.remove(weight);
            }
            self.graph.remove_node(idx);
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

        for sym in symbols {
            let _node_idx = self.get_or_create_node(&sym.id);
        }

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
