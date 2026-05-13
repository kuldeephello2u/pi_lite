use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use petgraph::stable_graph::{StableGraph, NodeIndex};
use petgraph::visit::EdgeRef;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use crate::graph::{SymbolId, SymbolTable};

pub const GRAPH_SCHEMA_VERSION: u32 = 3;
pub const PARSER_ADAPTER_VERSION: u32 = 1;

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

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FileFreshness {
    pub mtime_ns: u128,
    pub size_bytes: u64,
    pub content_hash: String,
    pub parser_adapter_version: u32,
    pub graph_schema_version: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GraphSnapshotEnvelope {
    pub graph_schema_version: u32,
    pub parser_adapter_version: u32,
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub symbol_table: SymbolTable,
    pub file_symbols: HashMap<String, Vec<String>>,
    pub file_freshness: HashMap<String, FileFreshness>,
}

pub struct GraphSnapshot {
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
}

pub struct GraphEngine {
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub symbol_table: SymbolTable,
    pub root: PathBuf,
    pub data_dir: PathBuf,
    pub file_symbols: HashMap<String, Vec<String>>,
    pub file_freshness: HashMap<String, FileFreshness>,
    pub adapters: Arc<crate::indexing::parsers::AdapterManager>,
}

impl GraphEngine {
    pub fn canonical_file_key(path: &Path) -> String {
        path.canonicalize()
            .unwrap_or_else(|_| path.to_path_buf())
            .to_string_lossy()
            .to_string()
    }

    pub fn compute_file_freshness(path: &Path, source: &str) -> Result<FileFreshness, String> {
        let metadata = std::fs::metadata(path).map_err(|e| e.to_string())?;
        let mtime_ns = metadata
            .modified()
            .ok()
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| d.as_nanos())
            .unwrap_or(0);

        Ok(FileFreshness {
            mtime_ns,
            size_bytes: metadata.len(),
            content_hash: blake3::hash(source.as_bytes()).to_hex().to_string(),
            parser_adapter_version: PARSER_ADAPTER_VERSION,
            graph_schema_version: GRAPH_SCHEMA_VERSION,
        })
    }

    pub fn should_index(path: &Path) -> bool {
        let s = path.to_string_lossy();
        if s.contains("/.git/") || s.contains("/target/") ||
           s.contains("/node_modules/") || s.contains("/.pi_lite/") ||
           s.contains("/venv/") || s.contains("/.venv/") ||
           s.contains("/__pycache__/") || s.contains("/dist/") ||
           s.contains("/build/") || s.contains("/.pytest_cache/") ||
           s.contains("/tmp/") || s.contains("/logs/") {
            return false;
        }
        matches!(path.extension().and_then(|e| e.to_str()), Some("rs" | "py" | "ts" | "tsx" | "js" | "jsx" | "go"))
    }

    pub fn new(root: PathBuf, data_dir: PathBuf) -> Self {
        Self {
            graph: StableGraph::new(),
            index: HashMap::new(),
            symbol_table: SymbolTable::new(),
            root,
            data_dir,
            file_symbols: HashMap::new(),
            file_freshness: HashMap::new(),
            adapters: Arc::new(crate::indexing::parsers::AdapterManager::new()),
        }
    }

    pub fn create_default_snapshot(&self, _version: Option<u64>) -> GraphSnapshot {
        GraphSnapshot {
            graph: self.graph.clone(),
            index: self.index.clone(),
        }
    }

    pub fn snapshot_envelope(&self) -> GraphSnapshotEnvelope {
        GraphSnapshotEnvelope {
            graph_schema_version: GRAPH_SCHEMA_VERSION,
            parser_adapter_version: PARSER_ADAPTER_VERSION,
            graph: self.graph.clone(),
            index: self.index.clone(),
            symbol_table: self.symbol_table.clone(),
            file_symbols: self.file_symbols.clone(),
            file_freshness: self.file_freshness.clone(),
        }
    }

    pub fn restore_from_envelope(&mut self, envelope: GraphSnapshotEnvelope) -> Result<(), String> {
        if envelope.graph_schema_version != GRAPH_SCHEMA_VERSION {
            return Err(format!("snapshot graph schema version mismatch: found {}, expected {}", envelope.graph_schema_version, GRAPH_SCHEMA_VERSION));
        }
        if envelope.parser_adapter_version != PARSER_ADAPTER_VERSION {
            return Err(format!("snapshot parser adapter version mismatch: found {}, expected {}", envelope.parser_adapter_version, PARSER_ADAPTER_VERSION));
        }
        self.graph = envelope.graph;
        self.index = envelope.index;
        self.symbol_table = envelope.symbol_table;
        self.file_symbols = envelope.file_symbols;
        self.file_freshness = envelope.file_freshness;
        Ok(())
    }

    pub fn get_or_create_node(&mut self, id: &str) -> NodeIndex {
        if let Some(&idx) = self.index.get(id) {
            idx
        } else {
            let symbol_id = self.symbol_table.get_or_insert(id);
            let idx = self.graph.add_node(symbol_id);
            self.index.insert(id.to_string(), idx);
            idx
        }
    }

    pub fn resolve_node(&self, idx: NodeIndex) -> Option<String> {
        self.graph
            .node_weight(idx)
            .and_then(|id| self.symbol_table.get(*id))
            .map(|s| s.to_string())
    }

    pub fn add_edge_dedup(&mut self, from: NodeIndex, to: NodeIndex, metadata: EdgeMetadata) {
        let exists = self.graph
            .edges_connecting(from, to)
            .any(|edge| edge.weight().kind == metadata.kind);
        if !exists {
            self.graph.add_edge(from, to, metadata);
        }
    }

    pub fn node_count(&self) -> usize { self.graph.node_count() }
    pub fn get_edge_count(&self) -> usize { self.graph.edge_count() }
    pub fn symbol_table_len(&self) -> usize { self.symbol_table.len() }

    pub fn inspect_file(&self, file_path: &str) -> serde_json::Value {
        let file_key = Self::canonical_file_key(Path::new(file_path));
        let symbol_ids = self.file_symbols.get(&file_key).cloned().unwrap_or_default();
        let mut outgoing_calls = Vec::new();

        for symbol_id in &symbol_ids {
            if let Some(node_idx) = self.index.get(symbol_id) {
                for edge in self.graph.edges_directed(*node_idx, petgraph::Direction::Outgoing) {
                    if edge.weight().kind == EdgeKind::Call {
                        if let Some(target_weight) = self.resolve_node(edge.target()) {
                            outgoing_calls.push(serde_json::json!({
                                "caller": symbol_id,
                                "callee": target_weight
                            }));
                        }
                    }
                }
            }
        }

        serde_json::json!({
            "file": file_path,
            "file_key": file_key,
            "symbols": symbol_ids,
            "outgoing_calls": outgoing_calls,
            "freshness": self.file_freshness.get(&file_key)
        })
    }
}
