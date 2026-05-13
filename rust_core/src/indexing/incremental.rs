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

        let abs_path = Path::new(file_path);
        let file_key = GraphEngine::canonical_file_key(abs_path);
        let freshness = GraphEngine::compute_file_freshness(abs_path, source)?;

        // Relativize for symbol IDs
        let rel_path = abs_path.strip_prefix(&self.root).unwrap_or(abs_path);
        let rel_path_str = rel_path.to_str().unwrap_or(file_path);

        let symbols = adapter.extract_symbols(&tree, source, rel_path_str);
        let calls = adapter.extract_calls(&tree, source, rel_path_str);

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

#[cfg(test)]
mod tests {
    use super::*;
    use petgraph::Direction;
    use std::fs;

    fn find_symbol_id(engine: &GraphEngine, suffix: &str) -> String {
        let mut matches: Vec<String> = engine
            .index
            .keys()
            .filter(|key| key.ends_with(suffix))
            .cloned()
            .collect();
        matches.sort();
        assert_eq!(matches.len(), 1, "expected one symbol ending with {suffix}, got {matches:?}");
        matches.remove(0)
    }

    fn assert_link_and_impact(engine: &mut GraphEngine, caller_suffix: &str, callee_suffix: &str) {
        let caller_id = find_symbol_id(engine, caller_suffix);
        let callee_id = find_symbol_id(engine, callee_suffix);

        let outgoing = engine.get_neighbors(&caller_id, EdgeKind::Call, Direction::Outgoing);
        assert!(
            outgoing.contains(&callee_id),
            "expected resolved call edge from {caller_id} to {callee_id}, got {outgoing:?}"
        );

        let impact = engine.analyze_impact_deterministic(&callee_id, 5);
        assert!(impact.risk_score > 0.0, "impact should be non-zero for linked callee");
        assert!(
            impact.impacted_nodes.iter().any(|node| node.symbol == caller_id),
            "expected impact on caller {caller_id}, got {:?}",
            impact.impacted_nodes
        );
    }

    #[test]
    fn python_cross_file_linker_resolves_unique_unqualified_call() {
        let tmp = tempfile::tempdir().expect("tempdir");
        let root = tmp.path();
        let caller = root.join("quant_actor.py");
        let callee = root.join("greeks_v.py");

        fs::write(
            &caller,
            r#"
def process_payload(buffer):
    return compute_greeks_for_buffer(buffer)
"#,
        ).expect("write caller");

        fs::write(
            &callee,
            r#"
def compute_greeks_for_buffer(buffer):
    return buffer
"#,
        ).expect("write callee");

        let mut engine = GraphEngine::new(root.to_path_buf(), root.join(".pi_lite"));
        engine.index_directory(root.to_str().unwrap()).expect("index directory");
        assert_link_and_impact(&mut engine, "quant_actor.process_payload", "greeks_v.compute_greeks_for_buffer");
    }

    #[test]
    fn python_alias_aware_linker_resolves_aliased_import() {
        let tmp = tempfile::tempdir().expect("tempdir");
        let root = tmp.path();
        let caller = root.join("quant_actor.py");
        let callee = root.join("greeks_v.py");

        fs::write(
            &caller,
            r#"
from greeks_v import compute_greeks_for_buffer as greeks

def process_payload(buffer):
    return greeks(buffer)
"#,
        ).expect("write caller");

        fs::write(
            &callee,
            r#"
def compute_greeks_for_buffer(buffer):
    return buffer
"#,
        ).expect("write callee");

        let mut engine = GraphEngine::new(root.to_path_buf(), root.join(".pi_lite"));
        engine.index_directory(root.to_str().unwrap()).expect("index directory");
        assert_link_and_impact(&mut engine, "quant_actor.process_payload", "greeks_v.compute_greeks_for_buffer");
    }

    #[test]
    fn python_module_alias_linker_resolves_graph_edge_and_impact() {
        let tmp = tempfile::tempdir().expect("tempdir");
        let root = tmp.path();
        let caller = root.join("quant_actor.py");
        let callee = root.join("greeks_v.py");

        fs::write(
            &caller,
            r#"
import greeks_v as gv

def process_payload(buffer):
    return gv.compute_greeks_for_buffer(buffer)
"#,
        ).expect("write caller");

        fs::write(
            &callee,
            r#"
def compute_greeks_for_buffer(buffer):
    return buffer
"#,
        ).expect("write callee");

        let mut engine = GraphEngine::new(root.to_path_buf(), root.join(".pi_lite"));
        engine.index_directory(root.to_str().unwrap()).expect("index directory");
        assert_link_and_impact(&mut engine, "quant_actor.process_payload", "greeks_v.compute_greeks_for_buffer");
    }
}
