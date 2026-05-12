use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use petgraph::stable_graph::{StableGraph, NodeIndex};
use petgraph::visit::EdgeRef;
use std::path::PathBuf;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub enum NodeKind {
    Symbol,
    File,
    Module,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub enum EdgeKind {
    Call,
    Import,
    BelongsTo,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EdgeMetadata {
    pub kind: EdgeKind,
    pub weight: f32,
}

impl EdgeMetadata {
    pub fn new(kind: EdgeKind, weight: f32) -> Self {
        Self { kind, weight }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SemanticChunk {
    pub id: String,
    pub name: String,
    pub range: pi_shared::Range,
}

pub struct GraphSnapshot {
    pub graph: StableGraph<String, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
}

pub struct GraphEngine {
    pub graph: StableGraph<String, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub root: PathBuf,
    pub data_dir: PathBuf,
}

impl GraphEngine {
    pub fn should_index(path: &std::path::Path) -> bool {
        let s = path.to_string_lossy();
        
        // Ignore noise directories
        if s.contains("/.git/") || s.contains("/target/") || 
           s.contains("/node_modules/") || s.contains("/.pi_lite/") ||
           s.contains("/venv/") || s.contains("/.venv/") ||
           s.contains("/__pycache__/") || s.contains("/dist/") ||
           s.contains("/build/") || s.contains("/.pytest_cache/") ||
           s.contains("/tmp/") || s.contains("/logs/") {
            return false;
        }

        // Supported extensions
        matches!(
            path.extension().and_then(|e| e.to_str()),
            Some("rs" | "py" | "ts" | "tsx" | "js" | "jsx" | "go")
        )
    }

    pub fn new(root: PathBuf, data_dir: PathBuf) -> Self {
        Self {
            graph: StableGraph::new(),
            index: HashMap::new(),
            root,
            data_dir,
        }
    }

    pub fn create_default_snapshot(&self, _version: Option<u64>) -> GraphSnapshot {
        GraphSnapshot {
            graph: self.graph.clone(),
            index: self.index.clone(),
        }
    }

    pub fn get_or_create_node(&mut self, id: &str) -> NodeIndex {
        if let Some(&idx) = self.index.get(id) {
            idx
        } else {
            let idx = self.graph.add_node(id.to_string());
            self.index.insert(id.to_string(), idx);
            idx
        }
    }

    pub fn node_count(&self) -> usize {
        self.graph.node_count()
    }

    pub fn get_edge_count(&self) -> usize {
        self.graph.edge_count()
    }

    pub fn inspect_file(&self, file_path: &str) -> serde_json::Value {
        let mut symbols = Vec::new();
        let mut outgoing_calls = Vec::new();

        // Convert file_path to the base module path format used in IDs
        let module_base = file_path.replace("/", "::").replace(".rs", "").replace(".py", "").replace(".js", "").replace(".ts", "").replace(".go", "");
        let module_prefix = if module_base.starts_with("::") {
            module_base[2..].to_string()
        } else {
            module_base.clone()
        };

        for node_idx in self.graph.node_indices() {
            if let Some(node_weight) = self.graph.node_weight(node_idx) {
                // If the node ID contains the module prefix, it belongs to this file
                if node_weight.contains(&module_prefix) {
                    symbols.push(node_weight.clone());
                    
                    // Get outgoing calls
                    for edge in self.graph.edges_directed(node_idx, petgraph::Direction::Outgoing) {
                        if edge.weight().kind == EdgeKind::Call {
                            if let Some(target_weight) = self.graph.node_weight(edge.target()) {
                                outgoing_calls.push(serde_json::json!({
                                    "caller": node_weight,
                                    "callee": target_weight
                                }));
                            }
                        }
                    }
                }
            }
        }

        serde_json::json!({
            "file": file_path,
            "symbols": symbols,
            "outgoing_calls": outgoing_calls
        })
    }
}
