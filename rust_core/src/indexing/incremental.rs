use tree_sitter::Parser;
use walkdir::WalkDir;
use std::path::Path;
use crate::graph::{
    GraphEngine,
    EdgeKind,
    EdgeMetadata,
    InvalidationReason,
    Stopwatch,
};
use petgraph::visit::IntoEdgeReferences;
use petgraph::visit::EdgeRef;

impl GraphEngine {
    pub fn index_directory(&mut self, path: &str) -> Result<(), String> {
        let sw = Stopwatch::start();
        let mut parser = Parser::new();
        let adapters = self.adapters.clone();

        let mut entries: Vec<_> = WalkDir::new(path)
            .into_iter()
            .filter_map(|e| e.ok())
            .filter(|e| e.file_type().is_file() && GraphEngine::should_index(e.path()))
            .collect();

        entries.sort_by_key(|e| e.path().to_path_buf());

        for entry in entries {
            let p = entry.path();
            if let Some(adapter) = adapters.get_adapter(p.to_str().unwrap_or("")) {
                if let Ok(source) = std::fs::read_to_string(p) {
                    let freshness = GraphEngine::compute_file_freshness(p, &source)?;
                    let file_key = GraphEngine::canonical_file_key(p);

                    if self.file_freshness.get(&file_key) == Some(&freshness) {
                        continue;
                    }

                    self.invalidate_file_exact(p.to_str().unwrap_or(""), InvalidationReason::FileChanged);

                    self.index_source(
                        &source,
                        p.to_str().unwrap_or(""),
                        adapter,
                        &mut parser,
                    )?;
                }
            }
        }

        self.resolve_unqualified_python_calls();
        self.telemetry.indexing.indexing_total_ms += sw.elapsed_ms();
        Ok(())
    }

    pub fn index_file(&mut self, file_path: &str) -> Result<(), String> {
        let sw = Stopwatch::start();
        let mut parser = Parser::new();
        let adapters = self.adapters.clone();

        if let Some(adapter) = adapters.get_adapter(file_path) {
            if let Ok(source) = std::fs::read_to_string(file_path) {
                let freshness = GraphEngine::compute_file_freshness(Path::new(file_path), &source)?;
                let file_key = GraphEngine::canonical_file_key(Path::new(file_path));

                if self.file_freshness.get(&file_key) == Some(&freshness) {
                    return Ok(());
                }

                self.invalidate_file_exact(file_path, InvalidationReason::FileChanged);

                self.index_source(
                    &source,
                    file_path,
                    adapter,
                    &mut parser,
                )?;

                self.resolve_unqualified_python_calls();
            }
        }

        self.telemetry.indexing.indexing_total_ms += sw.elapsed_ms();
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

        self.telemetry.indexing.indexed_files += 1;
        Ok(())
    }

    pub fn resolve_unqualified_python_calls(&mut self) {
        let index_keys: Vec<String> = self.index.keys().cloned().collect();
        let mut by_short_name: std::collections::HashMap<String, Vec<String>> = std::collections::HashMap::new();

        for key in &index_keys {
            if let Some(short) = key.rsplit('.').next() {
                if key.contains('.') && !short.is_empty() {
                    by_short_name.entry(short.to_string()).or_default().push(key.clone());
                }
            }
        }

        for values in by_short_name.values_mut() {
            values.sort();
            values.dedup();
        }

        let mut pending_edges: Vec<(String, String)> = Vec::new();

        for edge in self.graph.edge_references() {
            if edge.weight().kind != EdgeKind::Call {
                continue;
            }

            let Some(caller) = self.resolve_node(edge.source()) else { continue; };
            let Some(callee) = self.resolve_node(edge.target()) else { continue; };

            if callee.contains('.') {
                continue;
            }

            let Some(candidates) = by_short_name.get(&callee) else { continue; };
            if candidates.len() == 1 && candidates[0] != callee {
                pending_edges.push((caller, candidates[0].clone()));
            }
        }

        pending_edges.sort();
        pending_edges.dedup();

        for (caller, resolved_callee) in pending_edges {
            let from = self.get_or_create_node(&caller);
            let to = self.get_or_create_node(&resolved_callee);
            self.add_edge_dedup(from, to, EdgeMetadata::new(EdgeKind::Call, 0.95));
        }
    }
}
