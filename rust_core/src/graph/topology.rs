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
    pub graph: StableGraph<u32, EdgeMetadata>,
    pub index: HashMap<u32, NodeIndex>,
}

pub struct GraphEngine {
    pub graph: StableGraph<u32, EdgeMetadata>,
    pub index: HashMap<u32, NodeIndex>,
    pub id_map: Vec<String>,
    pub reverse_index: HashMap<String, u32>,
    pub file_symbols: HashMap<String, Vec<NodeIndex>>,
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
            id_map: Vec::new(),
            reverse_index: HashMap::new(),
            file_symbols: HashMap::new(),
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
        if let Some(&u_id) = self.reverse_index.get(id) {
            if let Some(&idx) = self.index.get(&u_id) {
                return idx;
            }
            let idx = self.graph.add_node(u_id);
            self.index.insert(u_id, idx);
            idx
        } else {
            let next_id = self.id_map.len() as u32;
            self.id_map.push(id.to_string());
            self.reverse_index.insert(id.to_string(), next_id);
            let idx = self.graph.add_node(next_id);
            self.index.insert(next_id, idx);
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

        if let Some(nodes) = self.file_symbols.get(file_path) {
            for &node_idx in nodes {
                if let Some(&id_num) = self.graph.node_weight(node_idx) {
                    if let Some(symbol_id) = self.id_map.get(id_num as usize) {
                        symbols.push(symbol_id.clone());
                        
                        // Get outgoing calls
                        for edge in self.graph.edges_directed(node_idx, petgraph::Direction::Outgoing) {
                            if edge.weight().kind == EdgeKind::Call {
                                if let Some(&target_id_num) = self.graph.node_weight(edge.target()) {
                                    if let Some(target_symbol) = self.id_map.get(target_id_num as usize) {
                                        outgoing_calls.push(serde_json::json!({
                                            "caller": symbol_id,
                                            "callee": target_symbol
                                        }));
                                    }
                                }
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
