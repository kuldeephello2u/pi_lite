use tree_sitter::Parser;
use walkdir::WalkDir;
use std::path::Path;
use crate::graph::{
    GraphEngine,
    EdgeKind,
    EdgeMetadata,
};
use crate::indexing::parsers::AdapterManager;

impl GraphEngine {
    pub fn index_directory(&mut self, path: &str) -> Result<(), String> {
        let manager = AdapterManager::new();
        let mut parser = Parser::new();

        // 1. Collect and sort entries for deterministic processing
        let mut entries: Vec<_> = WalkDir::new(path)
            .into_iter()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_type().is_file() && GraphEngine::should_index(e.path()))
            .collect();

        entries.sort_by_key(|e| e.path().to_path_buf());

        // 2. Process sorted entries
        for entry in entries {
            let p = entry.path();
            if let Some(adapter) = manager.get_adapter(p.to_str().unwrap_or("")) {
                if let Ok(source) = std::fs::read_to_string(p) {
                    let freshness = GraphEngine::compute_file_freshness(p, &source)?;
                    let file_key = GraphEngine::canonical_file_key(p);

                    if self.file_freshness.get(&file_key) == Some(&freshness) {
                        continue;
                    }

                    self.index_source(
                        &source,
                        p.to_str().unwrap_or(""),
                        adapter,
                        &mut parser,
                    )?;
                }
            }
        }
        Ok(())
    }

    pub fn remove_file_nodes(&mut self, file_path: &str) {
        let file_key = GraphEngine::canonical_file_key(Path::new(file_path));

        if let Some(symbols) = self.file_symbols.remove(&file_key) {
            for symbol_id in symbols {
                if let Some(node_idx) = self.index.remove(&symbol_id) {
                    self.graph.remove_node(node_idx);
                }
            }
        }

        self.file_freshness.remove(&file_key);
    }

    pub fn index_file(&mut self, file_path: &str) -> Result<(), String> {
        let manager = AdapterManager::new();
        let mut parser = Parser::new();
        
        if let Some(adapter) = manager.get_adapter(file_path) {
            if let Ok(source) = std::fs::read_to_string(file_path) {
                let freshness = GraphEngine::compute_file_freshness(Path::new(file_path), &source)?;
                let file_key = GraphEngine::canonical_file_key(Path::new(file_path));

                if self.file_freshness.get(&file_key) == Some(&freshness) {
                    return Ok(());
                }

                // Remove old exact owned state first
                self.remove_file_nodes(file_path);

                self.index_source(
                    &source,
                    file_path,
                    adapter,
                    &mut parser,
                )?;
            }
        }
        Ok(())
    }

    pub fn index_source(
        &mut self,
        source: &str,
        file_path: &str,
        adapter: &dyn crate::indexing::parsers::LanguageAdapter,
        parser: &mut Parser,
    ) -> Result<(), String> {
        parser.set_language(&adapter.tree_sitter_language()).map_err(|e| e.to_string())?;
        let tree = parser.parse(source, None).ok_or("Failed to parse")?;

        let file_key = GraphEngine::canonical_file_key(Path::new(file_path));
        let freshness = GraphEngine::compute_file_freshness(Path::new(file_path), source)?;
        
        let symbols = adapter.extract_symbols(&tree, source, file_path);
        let calls = adapter.extract_calls(&tree, source, file_path);

        let mut owned_symbols = Vec::new();

        for sym in symbols {
            owned_symbols.push(sym.id.clone());
            let _node_idx = self.get_or_create_node(&sym.id);
        }

        for call in calls {
            if let Some(callee_name) = call.callee.local_name {
                let caller_idx = self.get_or_create_node(&call.caller);
                let callee_idx = self.get_or_create_node(&callee_name);
                self.add_edge_dedup(
                    caller_idx,
                    callee_idx,
                    EdgeMetadata::new(EdgeKind::Call, 1.0),
                );
            }
        }

        self.file_symbols.insert(file_key.clone(), owned_symbols);
        self.file_freshness.insert(file_key, freshness);

        Ok(())
    }
}
